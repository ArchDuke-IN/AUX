"""Serialized per-room actor (FR-VOTE-04, REL-03, REL-04, REL-05, SCALE-02)."""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from app.domain.errors import DomainError, ErrorCode
from app.domain.models import AddMode, Role, RoomState, RoomStatus, VoteValue
from app.domain.room_engine import CommandResult, RoomEngine
from app.infra.logging import room_id_var
from app.infra.rate_limiter import RateLimiter
from app.infra.redis_coord import RedisCoordinator
from app.infra.telemetry import (
    ACTIVE_ROOMS,
    COMMAND_ERRORS_TOTAL,
    COMMAND_LATENCY_SECONDS,
    ROOM_ACTOR_QUEUE_DEPTH,
    get_tracer,
)
from app.persistence.repository import RoomRepository
from app.schemas.protocol import ClientMessageType, ServerMessageType

logger = logging.getLogger(__name__)


def now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class ActorCommand:
    """Message queued into a RoomActor's inbox."""

    command_type: str
    command_id: str | None
    participant_id: str
    session_id: str
    payload: dict[str, Any]
    client_room_version: int | None
    ip_address: str | None
    future: asyncio.Future[dict[str, Any]] | None = None


Broadcaster = Callable[[str, dict[str, Any], str | None], Awaitable[None]]


class RoomActor:
    """Single-threaded asyncio actor owning one active room's state."""

    def __init__(
        self,
        state: RoomState,
        repo: RoomRepository,
        coord: RedisCoordinator,
        rate_limiter: RateLimiter,
        broadcaster: Broadcaster,
        *,
        inactivity_pause_s: int = 600,
        presence_grace_s: int = 10,
        on_stop: Callable[[str], None] | None = None,
    ) -> None:
        self.state = state
        self.repo = repo
        self.coord = coord
        self.rate_limiter = rate_limiter
        self.broadcaster = broadcaster
        self.inactivity_pause_s = inactivity_pause_s
        self.presence_grace_s = presence_grace_s
        self.on_stop = on_stop

        self.inbox: asyncio.Queue[ActorCommand] = asyncio.Queue()
        self._running = False
        self._main_task: asyncio.Task | None = None
        self._ticker_task: asyncio.Task | None = None
        self._lease_task: asyncio.Task | None = None
        self._last_zero_participants_ms: int | None = None
        self._disconnect_deadlines: dict[str, int] = {}

    @property
    def room_id(self) -> str:
        return self.state.room_id

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        ACTIVE_ROOMS.inc()
        self._main_task = asyncio.create_task(self._run_loop(), name=f"actor-{self.room_id}")
        self._ticker_task = asyncio.create_task(self._tick_loop(), name=f"tick-{self.room_id}")
        self._lease_task = asyncio.create_task(self._lease_loop(), name=f"lease-{self.room_id}")

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        for task in (self._ticker_task, self._lease_task, self._main_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        await self.coord.release_room_lease(self.room_id)
        ACTIVE_ROOMS.dec()
        if self.on_stop:
            self.on_stop(self.room_id)

    async def submit(self, cmd: ActorCommand) -> dict[str, Any]:
        """Enqueue a command and await its serialized execution result."""
        loop = asyncio.get_running_loop()
        if cmd.future is None:
            cmd.future = loop.create_future()
        await self.inbox.put(cmd)
        ROOM_ACTOR_QUEUE_DEPTH.labels(room_id=self.room_id).set(self.inbox.qsize())
        return await cmd.future

    async def mark_connected(self, participant_id: str, connected: bool) -> None:
        """Update participant connection status (FR-PRES-01)."""
        p = self.state.participants.get(participant_id)
        if p is None:
            return
        ts = now_ms()
        p.last_seen_ms = ts
        if connected:
            self._disconnect_deadlines.pop(participant_id, None)
            self._last_zero_participants_ms = None
            if not p.is_connected:
                p.is_connected = True
                await self._broadcast_event(
                    ServerMessageType.DELTA_PRESENCE,
                    RoomEngine.presence_delta(self.state),
                )
        else:
            # 10-second grace period before marking offline (FR-PRES-01)
            self._disconnect_deadlines[participant_id] = ts + (self.presence_grace_s * 1000)

    def build_snapshot_envelope(self, participant_id: str) -> dict[str, Any]:
        p = self.state.participants.get(participant_id)
        for_host = p is not None and p.role == Role.HOST
        return {
            "v": 1,
            "type": ServerMessageType.SNAPSHOT.value,
            "command_id": None,
            "room_id": self.room_id,
            "room_version": self.state.room_version,
            "payload": RoomEngine.build_snapshot(self.state, now_ms(), for_host=for_host),
        }

    async def _run_loop(self) -> None:
        token = room_id_var.set(self.room_id)
        try:
            while self._running:
                cmd = await self.inbox.get()
                ROOM_ACTOR_QUEUE_DEPTH.labels(room_id=self.room_id).set(self.inbox.qsize())
                try:
                    resp = await self._process_command(cmd)
                    if cmd.future and not cmd.future.done():
                        cmd.future.set_result(resp)
                except Exception as exc:
                    logger.exception("Unhandled error in room actor %s: %s", self.room_id, exc)
                    if cmd.future and not cmd.future.done():
                        cmd.future.set_result(
                            self._error_envelope(
                                cmd.command_id,
                                ErrorCode.TEMPORARILY_UNAVAILABLE,
                                "Internal server error",
                            )
                        )
                finally:
                    self.inbox.task_done()
        except asyncio.CancelledError:
            pass
        finally:
            room_id_var.reset(token)

    async def _process_command(self, cmd: ActorCommand) -> dict[str, Any]:
        tracer = get_tracer()
        start = time.perf_counter()
        with tracer.start_as_current_span(f"actor.{cmd.command_type}") as span:
            span.set_attribute("room.id", self.room_id)
            span.set_attribute("command.type", cmd.command_type)

            # 1. Revocation check (SEC-04: Redis denylist checked on every command)
            if await self.coord.is_session_revoked(cmd.session_id):
                return self._error_envelope(
                    cmd.command_id, ErrorCode.SESSION_REVOKED, "Session has been revoked"
                )

            # 2. Rate limiting (SEC-06, REL-06)
            allowed, retry_ms = await self.rate_limiter.check_command_limits(
                self.room_id, cmd.participant_id
            )
            if not allowed:
                return self._error_envelope(
                    cmd.command_id,
                    ErrorCode.RATE_LIMITED,
                    "Rate limit exceeded",
                    retry_after_ms=retry_ms,
                )

            # 3. Idempotency check (FR-VOTE-03: Redis 24h cache, DB fallback)
            if cmd.command_id:
                cached = await self.coord.get_cached_command_result(self.room_id, cmd.command_id)
                if cached is not None:
                    return cached
                db_cached = await self.repo.get_idempotent_result(self.room_id, cmd.command_id)
                if db_cached is not None:
                    await self.coord.cache_command_result(self.room_id, cmd.command_id, db_cached)
                    return db_cached

            # 4. Execute domain mutation against a snapshot copy for rollback safety (REL-05)
            prev_state = self.state.clone()
            ts = now_ms()
            new_invite_token: str | None = None
            try:
                result, new_invite_token = await self._execute_domain(cmd, ts)
            except DomainError as exc:
                self.state = prev_state
                err = self._error_envelope(
                    cmd.command_id, exc.code, exc.message, details=exc.details
                )
                if cmd.command_id and exc.code in (
                    ErrorCode.NO_OP_STALE_TRACK,
                    ErrorCode.QUEUE_FULL,
                ):
                    await self.coord.cache_command_result(self.room_id, cmd.command_id, err)
                return err

            ack_payload = {
                "command_id": cmd.command_id or "",
                "room_version": result.room_version,
                "result": result.ack_payload,
            }
            if result.duplicate_upvoted:
                ack_payload["code"] = ErrorCode.DUPLICATE_UPVOTED.value

            ack_env = {
                "v": 1,
                "type": ServerMessageType.COMMAND_ACK.value,
                "command_id": cmd.command_id,
                "room_id": self.room_id,
                "room_version": result.room_version,
                "payload": ack_payload,
            }

            # 5. Persist to PostgreSQL BEFORE broadcasting (REL-03, REL-05)
            try:
                await self.repo.persist_room_mutation(
                    self.state,
                    command_id=cmd.command_id,
                    participant_id=cmd.participant_id,
                    command_type=cmd.command_type,
                    payload=cmd.payload,
                    result_payload=ack_env,
                    ip_address=cmd.ip_address,
                )
                if new_invite_token is not None:
                    await self.repo.regenerate_invite_token(self.room_id, new_invite_token)
            except (SQLAlchemyError, OSError) as exc:
                logger.error("PostgreSQL write failed for room %s: %s", self.room_id, exc)
                self.state = prev_state
                return self._error_envelope(
                    cmd.command_id,
                    ErrorCode.TEMPORARILY_UNAVAILABLE,
                    "Database temporarily unavailable",
                )

            # 6. Cache idempotent response & record revocations
            if cmd.command_id:
                await self.coord.cache_command_result(self.room_id, cmd.command_id, ack_env)

            # 7. Broadcast deltas/events (local + Redis pub/sub)
            for ev_type, ev_payload in result.events:
                await self._broadcast_event(ev_type, ev_payload)

            elapsed = time.perf_counter() - start
            COMMAND_LATENCY_SECONDS.labels(command_type=cmd.command_type).observe(elapsed)
            return ack_env

    async def _execute_domain(
        self, cmd: ActorCommand, ts: int
    ) -> tuple[CommandResult, str | None]:
        t = cmd.command_type
        p = cmd.payload
        pid = cmd.participant_id

        if t == ClientMessageType.ADD_TRACK:
            res = RoomEngine.add_track(
                self.state,
                pid,
                track_id=str(uuid.uuid4()),
                source=p["source"],
                provider_track_id=p["provider_track_id"],
                title=p["title"],
                artist=p["artist"],
                duration_ms=p["duration_ms"],
                artwork_url=p.get("artwork_url"),
                now_ms=ts,
            )
            return res, None

        if t == ClientMessageType.VOTE:
            res = RoomEngine.vote(
                self.state,
                pid,
                track_id=p["track_id"],
                value=VoteValue(p["value"]),
            )
            return res, None

        if t == ClientMessageType.VOTE_SKIP:
            res = RoomEngine.vote_skip(
                self.state,
                pid,
                track_id=p["track_id"],
                now_ms=ts,
            )
            return res, None

        if t == ClientMessageType.REMOVE_TRACK:
            res = RoomEngine.remove_track(
                self.state,
                pid,
                track_id=p["track_id"],
                now_ms=ts,
            )
            return res, None

        if t == ClientMessageType.PLAY:
            return RoomEngine.play(self.state, pid, now_ms=ts), None

        if t == ClientMessageType.PAUSE:
            return RoomEngine.pause(self.state, pid, now_ms=ts), None

        if t == ClientMessageType.SEEK:
            return RoomEngine.seek(self.state, pid, position_ms=p["position_ms"], now_ms=ts), None

        if t == ClientMessageType.SET_ADD_MODE:
            return (
                RoomEngine.set_add_mode(self.state, pid, add_mode=AddMode(p["add_mode"])),
                None,
            )

        if t == ClientMessageType.SET_SKIP_THRESHOLD:
            return (
                RoomEngine.set_skip_threshold(
                    self.state, pid, threshold=p["skip_threshold"], now_ms=ts
                ),
                None,
            )

        if t == ClientMessageType.REMOVE_PARTICIPANT:
            res = RoomEngine.remove_participant(
                self.state, pid, target_participant_id=p["participant_id"]
            )
            return res, None

        if t == ClientMessageType.REGENERATE_INVITE:
            import secrets

            RoomEngine._ensure_active_room(self.state)
            RoomEngine._require_host(self.state, pid)
            new_token = secrets.token_urlsafe(16)
            self.state.room_version += 1
            return (
                CommandResult(
                    room_version=self.state.room_version,
                    events=[],
                    ack_payload={"invite_regenerated": True},
                ),
                new_token,
            )

        if t == ClientMessageType.END_ROOM:
            return RoomEngine.end_room(self.state, pid, now_ms=ts), None

        raise DomainError(ErrorCode.INVALID_MESSAGE, f"Unsupported command: {t}")

    async def _tick_loop(self) -> None:
        """Periodic check for auto-advance (FR-SYNC-07), presence grace (FR-PRES-01), inactivity pause (FR-ROOM-03)."""
        try:
            while self._running:
                await asyncio.sleep(0.5)
                try:
                    ts = now_ms()

                    # 1. Auto-advance on track end + 1s grace
                    if self.state.status == RoomStatus.PLAYING:
                        prev_state = self.state.clone()
                        res = RoomEngine.advance_if_finished(self.state, ts)
                        if res is not None:
                            try:
                                await self.repo.persist_room_mutation(
                                    self.state,
                                    command_id=None,
                                    participant_id=None,
                                    command_type="system.auto_advance",
                                    payload={},
                                    result_payload={"room_version": res.room_version},
                                )
                                for ev_type, ev_payload in res.events:
                                    await self._broadcast_event(ev_type, ev_payload)
                            except (SQLAlchemyError, OSError):
                                self.state = prev_state

                    # 2. Presence offline grace expiration & host transfer (FR-PRES-01, FR-ROLE-01)
                    expired = [
                        pid
                        for pid, deadline in self._disconnect_deadlines.items()
                        if ts >= deadline
                    ]
                    for pid in expired:
                        self._disconnect_deadlines.pop(pid, None)
                        p = self.state.participants.get(pid)
                        if p and p.is_connected:
                            p.is_connected = False
                            transfer = RoomEngine.transfer_host_if_needed(self.state, pid)
                            await self._broadcast_event(
                                ServerMessageType.DELTA_PRESENCE,
                                RoomEngine.presence_delta(self.state),
                            )
                            if transfer:
                                _, evs = transfer
                                for ev_type, ev_payload in evs:
                                    await self._broadcast_event(ev_type, ev_payload)

                    # 3. Inactivity pause after 10 min with zero connected participants (FR-ROOM-03)
                    connected_count = sum(
                        1 for p in self.state.participants.values() if p.is_connected
                    )
                    if connected_count == 0:
                        if self._last_zero_participants_ms is None:
                            self._last_zero_participants_ms = ts
                        elif (
                            self.state.status == RoomStatus.PLAYING
                            and ts - self._last_zero_participants_ms >= self.inactivity_pause_s * 1000
                        ):
                            prev_state = self.state.clone()
                            res = RoomEngine.pause(self.state, None, now_ms=ts, system=True)
                            try:
                                await self.repo.persist_room_mutation(
                                    self.state,
                                    command_id=None,
                                    participant_id=None,
                                    command_type="system.inactivity_pause",
                                    payload={},
                                    result_payload={"room_version": res.room_version},
                                )
                                for ev_type, ev_payload in res.events:
                                    await self._broadcast_event(ev_type, ev_payload)
                            except (SQLAlchemyError, OSError):
                                self.state = prev_state
                    else:
                        self._last_zero_participants_ms = None
                except Exception as exc:
                    logger.exception("Error in room actor %s tick loop: %s", self.room_id, exc)
        except asyncio.CancelledError:
            pass

    async def _lease_loop(self) -> None:
        """Renew 10s Redis ownership lease every 4s (SCALE-02, REL-04)."""
        try:
            while self._running:
                await asyncio.sleep(4.0)
                ok = await self.coord.renew_room_lease(self.room_id)
                if not ok:
                    logger.warning("Lost Redis lease for room %s; stopping local actor", self.room_id)
                    asyncio.create_task(self.stop())
                    break
        except asyncio.CancelledError:
            pass

    async def _broadcast_event(self, event_type: str | ServerMessageType, payload: dict) -> None:
        ev_name = event_type.value if isinstance(event_type, ServerMessageType) else event_type
        envelope = {
            "v": 1,
            "type": ev_name,
            "command_id": None,
            "room_id": self.room_id,
            "room_version": self.state.room_version,
            "payload": payload,
        }
        await self.broadcaster(self.room_id, envelope, None)
        await self.coord.publish_room_event(self.room_id, envelope)

    def _error_envelope(
        self,
        command_id: str | None,
        code: ErrorCode,
        message: str,
        *,
        retry_after_ms: int | None = None,
        details: dict | None = None,
    ) -> dict[str, Any]:
        COMMAND_ERRORS_TOTAL.labels(code=code.value).inc()
        payload: dict[str, Any] = {
            "command_id": command_id,
            "code": code.value,
            "message": message,
        }
        if retry_after_ms is not None:
            payload["retry_after_ms"] = retry_after_ms
        if details:
            payload["details"] = details
        return {
            "v": 1,
            "type": ServerMessageType.COMMAND_ERROR.value,
            "command_id": command_id,
            "room_id": self.room_id,
            "room_version": self.state.room_version,
            "payload": payload,
        }
