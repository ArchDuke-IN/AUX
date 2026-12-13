"""Integration tests for REST endpoints, security headers, WebSocket protocol, and search."""

import uuid
from urllib.parse import parse_qs, urlparse

import pytest
from starlette.testclient import TestClient


async def _login_host(client, email: str = "host@example.com") -> None:
    r1 = await client.post("/v1/auth/magic-link", json={"email": email, "display_name": "DJ Host"})
    assert r1.status_code == 200
    cb_url = r1.json()["dev_callback_url"]
    token = parse_qs(urlparse(cb_url).query)["token"][0]
    r2 = await client.get(f"/v1/auth/callback?token={token}")
    assert r2.status_code == 200


@pytest.mark.asyncio
async def test_security_headers_and_health_endpoints(client) -> None:
    r = await client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
    assert "Content-Security-Policy" in r.headers
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert "max-age=15552000" in r.headers["Strict-Transport-Security"]

    r_ready = await client.get("/readyz")
    assert r_ready.status_code == 200
    assert r_ready.json() == {"status": "ready", "postgres": True, "redis": True}

    r_metrics = await client.get("/metrics")
    assert r_metrics.status_code == 200
    assert "aux_command_latency_seconds" in r_metrics.text


@pytest.mark.asyncio
async def test_auth_room_lifecycle_and_search_cache(client) -> None:
    await _login_host(client)
    me = await client.get("/v1/me")
    assert me.status_code == 200
    assert me.json()["email"] == "host@example.com"

    # Create room
    rc = await client.post("/v1/rooms", json={"name": "Friday Mix"})
    assert rc.status_code == 201
    room_data = rc.json()
    room_id = room_data["room_id"]
    invite_token = room_data["invite_token"]

    # Hosted rooms
    hosted = await client.get("/v1/rooms/hosted")
    assert hosted.status_code == 200
    assert any(r["room_id"] == room_id for r in hosted.json())

    # Preview & Join
    prev = await client.get(f"/v1/rooms/{invite_token}/preview")
    assert prev.status_code == 200
    assert prev.json()["name"] == "Friday Mix"

    join = await client.post(f"/v1/rooms/{invite_token}/join", json={"display_name": "Alice"})
    assert join.status_code == 200
    assert join.json()["role"] == "guest"

    # Search caching (SCALE-06)
    s1 = await client.get("/v1/search/tracks?q=midnight")
    assert s1.status_code == 200
    assert s1.json()["cached"] is False
    s2 = await client.get("/v1/search/tracks?q=midnight")
    assert s2.status_code == 200
    assert s2.json()["cached"] is True

    # Internal inspector & feature flags (OPS-05, OPS-06)
    insp = await client.get(
        f"/internal/rooms/{room_id}", headers={"x-admin-key": "test-admin-key"}
    )
    assert insp.status_code == 200
    assert insp.json()["room_id"] == room_id

    ff = await client.put(
        "/internal/feature-flags/vinyl_mode",
        headers={"x-admin-key": "test-admin-key"},
        json={"enabled": True, "rollout_percentage": 50, "description": "Vinyl UI"},
    )
    assert ff.status_code == 200
    assert ff.json()["rollout_percentage"] == 50

    # Delete room (PRIV-02)
    dr = await client.delete(f"/v1/rooms/{room_id}")
    assert dr.status_code == 204


def test_websocket_snapshot_and_clock_ping(test_app) -> None:
    """FR-RT-02, FR-SYNC-03: Snapshot on connect before any delta, and NTP clock.ping/pong."""
    with TestClient(test_app) as tc:
        r1 = tc.post("/v1/auth/magic-link", json={"email": "ws@example.com"})
        cb_url = r1.json()["dev_callback_url"]
        tok = parse_qs(urlparse(cb_url).query)["token"][0]
        tc.get(f"/v1/auth/callback?token={tok}")

        rc = tc.post("/v1/rooms", json={"name": "WS Room"}).json()
        room_id = rc["room_id"]
        invite = rc["invite_token"]
        join = tc.post(f"/v1/rooms/{invite}/join", json={"display_name": "Bob"}).json()

        with tc.websocket_connect(f"/v1/rooms/{room_id}/ws?token={join['session_token']}") as ws:
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"
            assert snap["room_id"] == room_id

            ws.send_json(
                {
                    "v": 1,
                    "type": "clock.ping",
                    "command_id": str(uuid.uuid4()),
                    "room_id": room_id,
                    "room_version": 0,
                    "payload": {"client_send_ms": 123456},
                }
            )
            pong = ws.receive_json()
            while pong["type"] == "delta.presence":
                pong = ws.receive_json()
            assert pong["type"] == "clock.pong"
            assert pong["payload"]["client_send_ms"] == 123456
            assert pong["payload"]["server_recv_ms"] <= pong["payload"]["server_send_ms"]
