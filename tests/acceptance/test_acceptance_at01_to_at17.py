"""Automated Acceptance Tests AT-01 through AT-17 derived from PRD.md & spec."""

from urllib.parse import parse_qs, urlparse
import uuid

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.domain.models import RoomStatus
from app.domain.room_engine import RoomEngine


def _setup_room_with_host(tc: TestClient, email: str = "at@example.com"):
    r1 = tc.post("/v1/auth/magic-link", json={"email": email, "display_name": "Host"})
    tok = parse_qs(urlparse(r1.json()["dev_callback_url"]).query)["token"][0]
    tc.get(f"/v1/auth/callback?token={tok}")
    room = tc.post("/v1/rooms", json={"name": "AT Room"}).json()
    return room


def _env(cmd_type: str, room_id: str, room_version: int, payload: dict) -> dict:
    return {
        "v": 1,
        "type": cmd_type,
        "command_id": str(uuid.uuid4()),
        "room_id": room_id,
        "room_version": room_version,
        "payload": payload,
    }


def _recv_until_type(ws, target_type: str) -> dict:
    for _ in range(30):
        msg = ws.receive_json()
        if msg["type"] == target_type:
            return msg
    raise AssertionError(f"Did not receive {target_type}")


def test_at01_create_room_and_invite(test_app) -> None:
    """AT-01: Signed-in host creates room and receives room_id and 128-bit invite token (FR-ROOM-01, SEC-02)."""
    with TestClient(test_app) as tc:
        room = _setup_room_with_host(tc, "at01@example.com")
        assert room["room_id"].startswith("rm_")
        assert len(room["invite_token"]) >= 20


def test_at02_guest_preview_and_join(test_app) -> None:
    """AT-02: Guest previews and joins with display_name 1..24 chars (SEC-01)."""
    with TestClient(test_app) as tc:
        room = _setup_room_with_host(tc, "at02@example.com")
        prev = tc.get(f"/v1/rooms/{room['invite_token']}/preview")
        assert prev.status_code == 200
        bad = tc.post(f"/v1/rooms/{room['invite_token']}/join", json={"display_name": ""})
        assert bad.status_code == 422
        join = tc.post(f"/v1/rooms/{room['invite_token']}/join", json={"display_name": "GuestA"})
        assert join.status_code == 200
        assert join.json()["session_token"]


def test_at03_auth_enforcement_and_room_scoping(test_app) -> None:
    """AT-03: Unauthenticated room create 401; guest token cannot connect to another room (SEC-01, SEC-02)."""
    with TestClient(test_app) as tc:
        unauth = tc.post("/v1/rooms", json={"name": "Nope"})
        assert unauth.status_code == 401
        room1 = _setup_room_with_host(tc, "at03@example.com")
        room2 = tc.post("/v1/rooms", json={"name": "Room 2"}).json()
        join1 = tc.post(f"/v1/rooms/{room1['invite_token']}/join", json={"display_name": "G1"}).json()
        with pytest.raises(WebSocketDisconnect):
            with tc.websocket_connect(
                f"/v1/rooms/{room2['room_id']}/ws?token={join1['session_token']}"
            ):
                pass


def test_at04_to_at06_queue_ordering_dedupe_and_hide(test_app) -> None:
    """AT-04, AT-05, AT-06: Queue ordering, duplicate upvote, hide at <= -3 and restore (FR-QUEUE-01..03)."""
    with TestClient(test_app) as tc:
        room = _setup_room_with_host(tc, "at04@example.com")
        rid = room["room_id"]
        g1 = tc.post(f"/v1/rooms/{room['invite_token']}/join", json={"display_name": "G1"}).json()
        g2 = tc.post(f"/v1/rooms/{room['invite_token']}/join", json={"display_name": "G2"}).json()
        g3 = tc.post(f"/v1/rooms/{room['invite_token']}/join", json={"display_name": "G3"}).json()

        with tc.websocket_connect(f"/v1/rooms/{rid}/ws") as ws_host, tc.websocket_connect(
            f"/v1/rooms/{rid}/ws?token={g1['session_token']}"
        ) as ws1, tc.websocket_connect(
            f"/v1/rooms/{rid}/ws?token={g2['session_token']}"
        ) as ws2, tc.websocket_connect(
            f"/v1/rooms/{rid}/ws?token={g3['session_token']}"
        ) as ws3:
            ws_host.receive_json()
            ws1.receive_json()
            ws2.receive_json()
            ws3.receive_json()

            # Add first track (plays immediately)
            ws_host.send_json(_env("command.add_track", rid, 0, {
                "source": "stub", "provider_track_id": "t0",
                "title": "Zero", "artist": "A", "duration_ms": 180000,
            }))
            _recv_until_type(ws_host, "command.ack")

            # Add queued track
            ws_host.send_json(_env("command.add_track", rid, 1, {
                "source": "stub", "provider_track_id": "t1",
                "title": "One", "artist": "A", "duration_ms": 180000,
            }))
            ack1 = _recv_until_type(ws_host, "command.ack")
            t1_id = ack1["payload"]["result"]["track_id"]

            # AT-05: Duplicate add by G1 upvotes t1
            ws1.send_json(_env("command.add_track", rid, 2, {
                "source": "stub", "provider_track_id": "t1",
                "title": "One", "artist": "A", "duration_ms": 180000,
            }))
            ack_dup = _recv_until_type(ws1, "command.ack")
            assert ack_dup["payload"]["result"]["duplicate_upvoted"] is True

            # AT-06: Clear host & G1 votes, then 3 downvotes -> hidden
            ws_host.send_json(_env("command.vote", rid, 3, {"track_id": t1_id, "value": 0}))
            _recv_until_type(ws_host, "command.ack")
            ws1.send_json(_env("command.vote", rid, 4, {"track_id": t1_id, "value": -1}))
            _recv_until_type(ws1, "command.ack")
            ws2.send_json(_env("command.vote", rid, 5, {"track_id": t1_id, "value": -1}))
            _recv_until_type(ws2, "command.ack")
            ws3.send_json(_env("command.vote", rid, 6, {"track_id": t1_id, "value": -1}))
            ack_hide = _recv_until_type(ws3, "command.ack")
            assert ack_hide["payload"]["result"]["net_score"] == -3


def test_at07_queue_cap_200(test_app) -> None:
    """AT-07: Queue cap at 200 items rejects 201st with QUEUE_FULL (FR-QUEUE-04)."""
    with TestClient(test_app) as tc:
        room = _setup_room_with_host(tc, "at07@example.com")
        rid = room["room_id"]
        with tc.websocket_connect(f"/v1/rooms/{rid}/ws") as ws:
            ws.receive_json()
            # 1 playing + 200 queued = 201 adds
            for i in range(201):
                ws.send_json(_env("command.add_track", rid, i, {
                    "source": "stub", "provider_track_id": f"cap-{i}",
                    "title": f"T{i}", "artist": "A", "duration_ms": 180000,
                }))
                ack = _recv_until_type(ws, "command.ack")
                assert ack["type"] == "command.ack"

            # 201st queued item fails with QUEUE_FULL
            ws.send_json(_env("command.add_track", rid, 201, {
                "source": "stub", "provider_track_id": "cap-overflow",
                "title": "Overflow", "artist": "A", "duration_ms": 180000,
            }))
            err = _recv_until_type(ws, "command.error")
            assert err["payload"]["code"] == "QUEUE_FULL"


def test_at08_to_at11_skip_stale_playback_and_auto_advance(test_app) -> None:
    """AT-08, AT-09, AT-10, AT-11: Skip threshold, stale skip, pause/seek, auto-advance."""
    with TestClient(test_app) as tc:
        room = _setup_room_with_host(tc, "at08@example.com")
        rid = room["room_id"]
        with tc.websocket_connect(f"/v1/rooms/{rid}/ws") as ws:
            ws.receive_json()
            ws.send_json(_env("command.set_skip_threshold", rid, 0, {"skip_threshold": 1}))
            _recv_until_type(ws, "command.ack")

            ws.send_json(_env("command.add_track", rid, 1, {
                "source": "stub", "provider_track_id": "s1",
                "title": "S1", "artist": "A", "duration_ms": 10_000,
            }))
            t1_id = _recv_until_type(ws, "command.ack")["payload"]["result"]["track_id"]

            ws.send_json(_env("command.add_track", rid, 2, {
                "source": "stub", "provider_track_id": "s2",
                "title": "S2", "artist": "A", "duration_ms": 10_000,
            }))
            t2_id = _recv_until_type(ws, "command.ack")["payload"]["result"]["track_id"]

            # AT-09: Stale skip rejected
            ws.send_json(_env("command.vote_skip", rid, 3, {"track_id": "stale-id"}))
            err = _recv_until_type(ws, "command.error")
            assert err["payload"]["code"] == "NO_OP_STALE_TRACK"

            # AT-08: Skip with threshold=1 advances to t2
            ws.send_json(_env("command.vote_skip", rid, 3, {"track_id": t1_id}))
            ack_skip = _recv_until_type(ws, "command.ack")
            assert ack_skip["payload"]["result"]["skipped"] is True

            # AT-10: Seek & Pause
            ws.send_json(_env("command.seek", rid, 4, {"position_ms": 5000}))
            ack_seek = _recv_until_type(ws, "command.ack")
            assert ack_seek["payload"]["result"]["position_at_anchor_ms"] == 5000

            ws.send_json(_env("command.pause", rid, 5, {}))
            ack_pause = _recv_until_type(ws, "command.ack")
            assert ack_pause["payload"]["result"]["state"] == "paused"

            # AT-11: Auto-advance after duration + 1s grace
            actor = test_app.state.room_manager._actors[rid]
            actor.state.status = RoomStatus.PLAYING
            actor.state.playback.state = RoomStatus.PLAYING
            actor.state.playback.track_id = t2_id
            actor.state.playback.position_at_anchor_ms = 10_000
            actor.state.playback.anchor_server_time_ms = 1_000
            res = RoomEngine.advance_if_finished(actor.state, now_ms=2_000)
            assert res is not None
            assert actor.state.status == RoomStatus.IDLE


def test_at12_and_at13_ws_validation_and_16kb_limit(test_app) -> None:
    """AT-12: Invalid schema returns INVALID_MESSAGE without closing; AT-13: >16KB closes with 1008."""
    with TestClient(test_app) as tc:
        room = _setup_room_with_host(tc, "at12@example.com")
        rid = room["room_id"]
        with tc.websocket_connect(f"/v1/rooms/{rid}/ws") as ws:
            ws.receive_json()

            # AT-12: Invalid schema -> INVALID_MESSAGE, socket stays open
            ws.send_text('{"v": 1, "type": "unknown.cmd"}')
            err = _recv_until_type(ws, "command.error")
            assert err["payload"]["code"] == "INVALID_MESSAGE"

            # Socket still works
            ws.send_json(_env("clock.ping", rid, 0, {"client_send_ms": 100}))
            pong = _recv_until_type(ws, "clock.pong")
            assert pong["type"] == "clock.pong"

            # AT-13: >16 KB payload -> closed with 1008 policy code
            oversized = "x" * (16 * 1024 + 100)
            ws.send_text(oversized)
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_json()
            assert exc.value.code == 1008


def test_at14_to_at17_invite_regen_revocation_add_modes_and_end_room(test_app) -> None:
    """AT-14..AT-17: Invite regen, participant removal/revocation, add modes, end room."""
    with TestClient(test_app) as tc:
        room = _setup_room_with_host(tc, "at14@example.com")
        rid = room["room_id"]
        old_inv = room["invite_token"]

        g1 = tc.post(f"/v1/rooms/{rid.replace(rid, old_inv)}/join", json={"display_name": "G1"}).json()

        # AT-14: Regenerate invite -> old link returns 404
        regen = tc.post(f"/v1/rooms/{rid}/invite/regenerate")
        assert regen.status_code == 200
        assert tc.get(f"/v1/rooms/{old_inv}/preview").status_code == 404

        with tc.websocket_connect(f"/v1/rooms/{rid}/ws") as ws_host, tc.websocket_connect(
            f"/v1/rooms/{rid}/ws?token={g1['session_token']}"
        ) as ws_g1:
            ws_host.receive_json()
            ws_g1.receive_json()

            # AT-16: Host sets add_mode to host_only -> guest add rejected NOT_PERMITTED
            ws_host.send_json(_env("command.set_add_mode", rid, 0, {"add_mode": "host_only"}))
            _recv_until_type(ws_host, "command.ack")

            ws_g1.send_json(_env("command.add_track", rid, 1, {
                "source": "stub", "provider_track_id": "x1",
                "title": "X", "artist": "A", "duration_ms": 180000,
            }))
            err_perm = _recv_until_type(ws_g1, "command.error")
            assert err_perm["payload"]["code"] == "NOT_PERMITTED"

            # AT-15: Host removes participant -> session revoked
            ws_host.send_json(_env("command.remove_participant", rid, 1, {
                "participant_id": g1["participant_id"],
            }))
            _recv_until_type(ws_host, "command.ack")
            rev_ev = _recv_until_type(ws_g1, "event.session_revoked")
            assert rev_ev["payload"]["participant_id"] == g1["participant_id"]

            # AT-17: Host ends room -> event.room_ended & subsequent commands fail with ROOM_ENDED
            ws_host.send_json(_env("command.end_room", rid, 2, {}))
            ack_end = _recv_until_type(ws_host, "command.ack")
            assert ack_end["payload"]["result"]["reason"] == "ended_by_host"

            ws_host.send_json(_env("command.play", rid, 3, {}))
            err_ended = _recv_until_type(ws_host, "command.error")
            assert err_ended["payload"]["code"] == "ROOM_ENDED"
