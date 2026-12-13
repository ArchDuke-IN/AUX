"""WebSocket gateway, RoomManager, and cross-instance pub/sub fan-out."""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from pydantic import ValidationError

from app.domain.errors import ErrorCode
from app.domain.room_engine import RoomEngine
from app.infra.rate_limiter import RateLimiter
from app.infra.redis_coord import RedisCoordinator
from app.infra.telemetry import ACTIVE_SOCKETS, SYNC_SPREAD_MS, get_tracer
from app.persistence.repository import RoomRepository
from app.realtime.room_actor import ActorCommand, RoomActor
from app.schemas.protocol import (
    COMMAND_PAYLOAD_MODELS,
    ClientMessageType,
    ServerMessageType,
    WsEnvelope,
)
from app.services.auth_service import AuthService, TokenClaims

logger = logging.getLogger(__name__)

MAX_WS_MESSAGE_BYTES = 16 * 1024  # SEC-05: 16 KB max message size

ws_router = APIRouter()


@dataclass
class ConnectedSocket:
    websocket: WebSocket
    participant_id: str
    session_id: str
    room_id: str
    is_host: bool


class RoomManager:
    """Manages local RoomActors, socket registries, and Redis pub/sub fan-out."""

    def __init__(
        self,
        repo: RoomRepository,
        coord: RedisCoordinator,
        rate_limiter: RateLimiter,
        *,
        inactivity_pause_s: int = 600,
        presence_grace_s: int = 10,
    ) -> None:
        self.repo = repo
        self.coord = coord
        self.rate_limiter = rate_limiter
        self.inactivity_pause_s = inactivity_pause_s
        self.presence_grace_s = presence_grace_s

        self._actors: dict[str, RoomActor] = {}
        self._actor_locks: dict[str, asyncio.Lock] = {}
        self._sockets: dict[str, list[ConnectedSocket]] = {}
        self._pubsub_tasks: dict[str, asyncio.Task] = {}

    async def get_or_load_actor(self, room_id: str) -> RoomActor | None:
        """Return local RoomActor or rehydrate from PostgreSQL after acquiring Redis lease (SCALE-02, REL-04)."""
        actor = self._actors.get(room_id)
        if actor is not None:
            return actor

        lock = self._actor_locks.setdefault(room_id, asyncio.Lock())
        async with lock:
            actor = self._actors.get(room_id)
            if actor is not None:
                return actor

            acquired = await self.coord.acquire_room_lease(room_id)
            if not acquired:
                # Another instance owns the lease; still load read-through if needed or re-check
                logger.info("Room %s owned by another instance", room_id)

            state = await self.repo.load_room_state(room_id)
            if state is None:
                return None

            actor = RoomActor(
                state=state,
                repo=self.repo,
                coord=self.coord,
                rate_limiter=self.rate_limiter,
                broadcaster=self.broadcast_local,
                inactivity_pause_s=self.inactivity_pause_s,
                presence_grace_s=self.presence_grace_s,
                on_stop=self._on_actor_stopped,
            )
            self._actors[room_id] = actor
            actor.start()
            return actor

    def _on_actor_stopped(self, room_id: str) -> None:
        self._actors.pop(room_id, None)

    async def stop_all(self) -> None:
        for actor in list(self._actors.values()):
            await actor.stop()
        for task in list(self._pubsub_tasks.values()):
            task.cancel()
        self._pubsub_tasks.clear()

    async def register_socket(self, conn: ConnectedSocket) -> None:
        self._sockets.setdefault(conn.room_id, []).append(conn)
        ACTIVE_SOCKETS.inc()
        self._ensure_pubsub_listener(conn.room_id)

    async def unregister_socket(self, conn: ConnectedSocket) -> None:
        conns = self._sockets.get(conn.room_id, [])
        if conn in conns:
            conns.remove(conn)
            ACTIVE_SOCKETS.dec()
        if not conns:
            self._sockets.pop(conn.room_id, None)
            task = self._pubsub_tasks.pop(conn.room_id, None)
            if task and not task.done():
                task.cancel()

    def _ensure_pubsub_listener(self, room_id: str) -> None:
        if self.coord.redis is None or room_id in self._pubsub_tasks:
            return
        self._pubsub_tasks[room_id] = asyncio.create_task(
            self._pubsub_loop(room_id), name=f"pubsub-{room_id}"
        )

    async def _pubsub_loop(self, room_id: str) -> None:
        """Listen to Redis pub/sub for cross-instance fan-out (SCALE-03)."""
        if self.coord.redis is None:
            return
        pubsub = self.coord.redis.pubsub()
        channel = f"room:events:{room_id}"
        try:
            await pubsub.subscribe(channel)
            async for msg in pubsub.listen():
                if msg.get("type") != "message":
                    continue
                try:
                    data = json.loads(msg["data"])
                    if data.get("origin") == self.coord.instance_id:
                        continue
                    envelope = data.get("envelope")
                    if envelope:
                        await self.broadcast_local(room_id, envelope, None)
                except Exception as exc:
                    logger.warning("PubSub decode error on %s: %s", room_id, exc)
        except asyncio.CancelledError:
            pass
        finally:
            try:
                await pubsub.unsubscribe(channel)
                await pubsub.aclose()
            except Exception:
                pass

    async def broadcast_local(
        self,
        room_id: str,
        envelope: dict[str, Any],
        target_participant_id: str | None = None,
    ) -> None:
        conns = list(self._sockets.get(room_id, []))
        ev_type = envelope.get("type")
        revoked_pid = (
            envelope.get("payload", {}).get("participant_id")
            if ev_type == ServerMessageType.EVENT_SESSION_REVOKED.value
            else None
        )

        dead: list[ConnectedSocket] = []
        for conn in conns:
            if target_participant_id and conn.participant_id != target_participant_id:
                continue
            try:
                await conn.websocket.send_json(envelope)
                if revoked_pid and conn.participant_id == revoked_pid:
                    await self.coord.revoke_session(conn.session_id)
                    await conn.websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                    dead.append(conn)
            except Exception:
                dead.append(conn)

        for conn in dead:
            await self.unregister_socket(conn)


@ws_router.websocket("/v1/rooms/{room_id}/ws")
async def room_websocket(websocket: WebSocket, room_id: str) -> None:
    """WebSocket endpoint for real-time room protocol (FR-RT-01..05, SEC-05)."""
    app = websocket.app
    auth_service: AuthService = app.state.auth_service
    room_manager: RoomManager = app.state.room_manager

    # Extract token from query param, Authorization header, or cookie
    token = websocket.query_params.get("token")
    if not token:
        auth_hdr = websocket.headers.get("authorization", "")
        if auth_hdr.lower().startswith("bearer "):
            token = auth_hdr[7:].strip()
    if not token:
        token = websocket.cookies.get("aux_session")

    if not token:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    claims: TokenClaims | None = auth_service.verify_token(token)
    if claims is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    # Guest tokens are room-scoped (SEC-01)
    if claims.token_type == "guest" and claims.room_id != room_id:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    if await room_manager.coord.is_session_revoked(claims.session_id) or (
        await room_manager.repo.is_session_revoked_db(claims.session_id)
    ):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    actor = await room_manager.get_or_load_actor(room_id)
    if actor is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    participant_id = claims.participant_id
    if not participant_id and claims.user_id:
        # Host connecting with host cookie: find host participant in room
        for p in actor.state.participants.values():
            if p.user_id == claims.user_id:
                participant_id = p.participant_id
                break

    if not participant_id or participant_id not in actor.state.participants:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    p_state = actor.state.participants[participant_id]
    conn = ConnectedSocket(
        websocket=websocket,
        participant_id=participant_id,
        session_id=claims.session_id,
        room_id=room_id,
        is_host=(p_state.role.value == "host"),
    )
    # FR-RT-02: Mark participant connected before snapshot so snapshot reflects them,
    # then send snapshot before registering socket so no delta precedes snapshot.
    p_state.is_connected = True
    await websocket.send_json(actor.build_snapshot_envelope(participant_id))
    await room_manager.register_socket(conn)
    await actor._broadcast_event(
        ServerMessageType.DELTA_PRESENCE,
        RoomEngine.presence_delta(actor.state),
    )

    client_ip = websocket.client.host if websocket.client else None
    tracer = get_tracer()

    try:
        while True:
            msg = await websocket.receive()
            if msg["type"] == "websocket.disconnect":
                break
            raw_bytes = msg.get("bytes")
            raw_text = msg.get("text")
            if raw_bytes is not None:
                if len(raw_bytes) > MAX_WS_MESSAGE_BYTES:
                    await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                    break
                await websocket.send_json(
                    actor._error_envelope(None, ErrorCode.INVALID_MESSAGE, "Text frames required")
                )
                continue
            if raw_text is None:
                continue
            recv_ms = int(time.time() * 1000)

            # SEC-05, AT-12, AT-13: Reject messages > 16 KB and close with policy code
            if len(raw_text.encode("utf-8")) > MAX_WS_MESSAGE_BYTES:
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                break

            try:
                raw_json = json.loads(raw_text)
                env = WsEnvelope.model_validate(raw_json)
            except (json.JSONDecodeError, ValidationError):
                await websocket.send_json(
                    actor._error_envelope(
                        None,
                        ErrorCode.INVALID_MESSAGE,
                        "Invalid message envelope",
                    )
                )
                continue

            if env.room_id != room_id:
                await websocket.send_json(
                    actor._error_envelope(
                        str(env.command_id) if env.command_id else None,
                        ErrorCode.INVALID_MESSAGE,
                        "room_id mismatch",
                    )
                )
                continue

            # Optional client sync spread telemetry sample (PERF-03)
            if "sync_spread_ms" in env.payload and isinstance(
                env.payload["sync_spread_ms"], (int, float)
            ):
                SYNC_SPREAD_MS.observe(float(env.payload["sync_spread_ms"]))

            # FR-SYNC-03: Clock ping/pong (rate-limited + revocation-checked)
            if env.type == ClientMessageType.CLOCK_PING.value:
                if await room_manager.coord.is_session_revoked(claims.session_id):
                    await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                    break
                allowed, retry_ms = await actor.rate_limiter.check_command_limits(
                    room_id, participant_id
                )
                if not allowed:
                    await websocket.send_json(
                        actor._error_envelope(
                            str(env.command_id) if env.command_id else None,
                            ErrorCode.RATE_LIMITED,
                            "Rate limit exceeded",
                            retry_after_ms=retry_ms,
                        )
                    )
                    continue
                model_cls = COMMAND_PAYLOAD_MODELS[ClientMessageType.CLOCK_PING]
                try:
                    ping_data = model_cls.model_validate(env.payload)
                except ValidationError:
                    await websocket.send_json(
                        actor._error_envelope(
                            str(env.command_id) if env.command_id else None,
                            ErrorCode.INVALID_MESSAGE,
                            "Invalid clock.ping payload",
                        )
                    )
                    continue
                send_ms = max(recv_ms, int(time.time() * 1000))
                await websocket.send_json(
                    {
                        "v": 1,
                        "type": ServerMessageType.CLOCK_PONG.value,
                        "command_id": str(env.command_id) if env.command_id else None,
                        "room_id": room_id,
                        "room_version": actor.state.room_version,
                        "payload": {
                            "client_send_ms": ping_data.client_send_ms,
                            "server_recv_ms": recv_ms,
                            "server_send_ms": send_ms,
                        },
                    }
                )
                continue

            # Validate command type and payload schema (SEC-05)
            payload_cls = COMMAND_PAYLOAD_MODELS.get(env.type)
            if payload_cls is None:
                await websocket.send_json(
                    actor._error_envelope(
                        str(env.command_id) if env.command_id else None,
                        ErrorCode.INVALID_MESSAGE,
                        f"Unknown message type: {env.type}",
                    )
                )
                continue

            try:
                validated_payload = payload_cls.model_validate(env.payload)
            except ValidationError as exc:
                await websocket.send_json(
                    actor._error_envelope(
                        str(env.command_id) if env.command_id else None,
                        ErrorCode.INVALID_MESSAGE,
                        f"Invalid payload: {exc}",
                    )
                )
                continue

            # FR-RT-05: If client's version has a gap, send fresh snapshot
            if env.room_version < actor.state.room_version:
                await websocket.send_json(actor.build_snapshot_envelope(participant_id))

            cmd_id_str = str(env.command_id) if env.command_id else None
            with tracer.start_as_current_span("ws.command") as span:
                span.set_attribute("room.id", room_id)
                span.set_attribute("command.type", env.type)
                resp = await actor.submit(
                    ActorCommand(
                        command_type=env.type,
                        command_id=cmd_id_str,
                        participant_id=participant_id,
                        session_id=claims.session_id,
                        payload=validated_payload.model_dump(mode="json"),
                        client_room_version=env.room_version,
                        ip_address=client_ip,
                    )
                )

            await websocket.send_json(resp)
            if (
                resp.get("type") == ServerMessageType.COMMAND_ERROR.value
                and resp.get("payload", {}).get("code") == ErrorCode.SESSION_REVOKED.value
            ):
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                break

    except WebSocketDisconnect:
        pass
    finally:
        await room_manager.unregister_socket(conn)
        remaining = [
            c
            for c in room_manager._sockets.get(room_id, [])
            if c.participant_id == participant_id
        ]
        if not remaining:
            await actor.mark_connected(participant_id, False)
