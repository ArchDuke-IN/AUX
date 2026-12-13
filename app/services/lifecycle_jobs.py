"""Background lifecycle & retention jobs (FR-ROOM-03, PRIV-01, PRIV-02, PRIV-04)."""

import asyncio
from datetime import datetime, timedelta, timezone
import logging

import httpx
from sqlalchemy import select

from app.domain.room_engine import RoomEngine
from app.persistence.models import RoomModel
from app.persistence.repository import RoomRepository
from app.realtime.gateway import RoomManager

logger = logging.getLogger(__name__)


class LifecycleJobRunner:
    """Runs periodic room expiry and data retention sweeps."""

    def __init__(
        self,
        repo: RoomRepository,
        room_manager: RoomManager,
        *,
        room_expiry_seconds: int = 86400,
        command_log_retention_days: int = 90,
        ip_retention_days: int = 7,
        sweep_interval_seconds: float = 60.0,
        keepalive_enabled: bool = False,
        keepalive_interval_seconds: int = 180,
        keepalive_urls: list[str] | None = None,
    ) -> None:
        self.repo = repo
        self.room_manager = room_manager
        self.room_expiry_seconds = room_expiry_seconds
        self.command_log_retention_days = command_log_retention_days
        self.ip_retention_days = ip_retention_days
        self.sweep_interval_seconds = sweep_interval_seconds
        self.keepalive_enabled = keepalive_enabled
        self.keepalive_interval_seconds = max(30, keepalive_interval_seconds)
        self.keepalive_urls = [u for u in (keepalive_urls or []) if u]
        self._task: asyncio.Task | None = None
        self._keepalive_task: asyncio.Task | None = None
        self._running = False

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="lifecycle-jobs")
        if self.keepalive_enabled and self.keepalive_urls:
            self._keepalive_task = asyncio.create_task(
                self._keepalive_loop(), name="keepalive-ping"
            )

    async def stop(self) -> None:
        self._running = False
        for t in (self._task, self._keepalive_task):
            if t and not t.done():
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass

    async def run_once(self) -> dict[str, int]:
        expired_rooms = await self.expire_inactive_rooms()
        cleanup = await self.repo.run_retention_cleanup(
            command_log_days=self.command_log_retention_days,
            ip_days=self.ip_retention_days,
        )
        cleanup["expired_rooms"] = expired_rooms
        return cleanup

    async def expire_inactive_rooms(self) -> int:
        """FR-ROOM-03: Expire rooms 24h after last participant leaves / last activity."""
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=self.room_expiry_seconds)
        expired_count = 0
        async with self.repo.session_factory() as session:
            res = await session.execute(
                select(RoomModel).where(
                    RoomModel.status != "ended",
                    RoomModel.last_activity_at < cutoff,
                )
            )
            rooms = list(res.scalars())

        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        for room in rooms:
            actor = await self.room_manager.get_or_load_actor(room.id)
            if actor is None:
                continue
            connected = sum(1 for p in actor.state.participants.values() if p.is_connected)
            if connected > 0:
                continue
            try:
                res = RoomEngine.end_room(
                    actor.state, None, now_ms=now_ms, system=True, reason="expired"
                )
                await self.repo.persist_room_mutation(
                    actor.state,
                    command_id=None,
                    participant_id=None,
                    command_type="system.expire_room",
                    payload={},
                    result_payload={"room_version": res.room_version},
                )
                for ev_type, ev_payload in res.events:
                    await actor._broadcast_event(ev_type, ev_payload)
                await actor.stop()
                expired_count += 1
            except Exception as exc:
                logger.warning("Failed to expire room %s: %s", room.id, exc)
        return expired_count

    async def _loop(self) -> None:
        try:
            while self._running:
                try:
                    await self.run_once()
                except Exception as exc:
                    logger.warning("Lifecycle job sweep error: %s", exc)
                await asyncio.sleep(self.sweep_interval_seconds)
        except asyncio.CancelledError:
            pass

    async def _keepalive_loop(self) -> None:
        """Ping health/site URLs every 3 minutes to keep Render/Vercel warm."""
        try:
            while self._running:
                await asyncio.sleep(self.keepalive_interval_seconds)
                async with httpx.AsyncClient(timeout=10.0) as client:
                    for url in self.keepalive_urls:
                        try:
                            resp = await client.get(url)
                            logger.info("Keepalive ping %s -> %s", url, resp.status_code)
                        except Exception as exc:
                            logger.warning("Keepalive ping failed for %s: %s", url, exc)
        except asyncio.CancelledError:
            pass
