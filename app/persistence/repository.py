"""Async repository for persisting and rehydrating AUX state (REL-03, REL-04, REL-05)."""

from datetime import datetime, timedelta, timezone
import hashlib
import uuid

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.models import (
    AddMode,
    ParticipantState,
    PlaybackSnapshot,
    QueueItemState,
    Role,
    RoomState,
    RoomStatus,
    TrackStatus,
)
from app.persistence.models import (
    CommandLogModel,
    FeatureFlagModel,
    IdempotencyKeyModel,
    InviteTokenModel,
    PlaybackStateModel,
    QueueItemModel,
    ReportModel,
    RevocationModel,
    RoomMemberModel,
    RoomModel,
    SessionModel,
    SkipVoteModel,
    UserModel,
    VoteModel,
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_invite_token(raw_token: str) -> str:
    """SHA-256 hash of a 128-bit invite token (SEC-03)."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class RoomRepository:
    """Handles transactional PostgreSQL operations for rooms, users, and retention."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def load_room_state(self, room_id: str) -> RoomState | None:
        """Rehydrate complete RoomState from PostgreSQL (SCALE-02, REL-04)."""
        async with self.session_factory() as session:
            room = await session.get(RoomModel, room_id)
            if room is None:
                return None

            pb = await session.get(PlaybackStateModel, room_id)
            members_res = await session.execute(
                select(RoomMemberModel).where(
                    RoomMemberModel.room_id == room_id,
                    RoomMemberModel.revoked_at.is_(None),
                )
            )
            items_res = await session.execute(
                select(QueueItemModel).where(QueueItemModel.room_id == room_id)
            )
            votes_res = await session.execute(
                select(VoteModel).where(VoteModel.room_id == room_id)
            )
            skips_res = await session.execute(
                select(SkipVoteModel).where(SkipVoteModel.room_id == room_id)
            )

            votes_by_track: dict[str, dict[str, int]] = {}
            for v in votes_res.scalars():
                votes_by_track.setdefault(v.track_id, {})[v.participant_id] = v.value

            queue: list[QueueItemState] = []
            for item in items_res.scalars():
                queue.append(
                    QueueItemState(
                        track_id=item.id,
                        source=item.source,
                        provider_track_id=item.provider_track_id,
                        title=item.title,
                        artist=item.artist,
                        duration_ms=item.duration_ms,
                        artwork_url=item.artwork_url,
                        added_by_id=item.added_by_id,
                        added_by_name=item.added_by_name,
                        created_at_ms=item.created_at_ms,
                        status=TrackStatus(item.status),
                        votes=votes_by_track.get(item.id, {}),
                    )
                )

            participants: dict[str, ParticipantState] = {}
            for m in members_res.scalars():
                participants[m.id] = ParticipantState(
                    participant_id=m.id,
                    display_name=m.display_name,
                    role=Role(m.role),
                    joined_at_ms=m.joined_at_ms,
                    is_approved=m.is_approved,
                    is_connected=m.is_connected,
                    last_seen_ms=m.last_seen_ms,
                    user_id=m.user_id,
                )

            current_track_id = pb.track_id if pb else None
            skip_voters = {
                sv.participant_id
                for sv in skips_res.scalars()
                if current_track_id and sv.track_id == current_track_id
            }

            playback = PlaybackSnapshot(
                track_id=pb.track_id if pb else None,
                state=RoomStatus(pb.state) if pb else RoomStatus(room.status),
                position_at_anchor_ms=pb.position_at_anchor_ms if pb else 0,
                anchor_server_time_ms=pb.anchor_server_time_ms if pb else 0,
                playback_rate=pb.playback_rate if pb else 1.0,
            )

            return RoomState(
                room_id=room.id,
                name=room.name,
                host_user_id=room.host_user_id,
                room_version=room.room_version,
                status=RoomStatus(room.status),
                add_mode=AddMode(room.add_mode),
                skip_threshold=room.skip_threshold,
                hide_threshold=room.hide_threshold,
                playback=playback,
                participants=participants,
                queue=queue,
                skip_voters=skip_voters,
                ended_at_ms=(
                    int(room.ended_at.timestamp() * 1000) if room.ended_at else None
                ),
            )

    async def persist_room_mutation(
        self,
        state: RoomState,
        *,
        command_id: str | None,
        participant_id: str | None,
        command_type: str,
        payload: dict,
        result_payload: dict,
        ip_address: str | None = None,
    ) -> None:
        """Persist state-changing command atomically before broadcast (REL-03, REL-05)."""
        now = utcnow()
        async with self.session_factory() as session:
            async with session.begin():
                room = await session.get(RoomModel, state.room_id)
                if room is None:
                    raise ValueError(f"Room {state.room_id} not found")

                room.status = state.status.value
                room.room_version = state.room_version
                room.add_mode = state.add_mode.value
                room.skip_threshold = state.skip_threshold
                room.hide_threshold = state.hide_threshold
                room.host_user_id = state.host_user_id
                room.last_activity_at = now
                if state.ended_at_ms is not None and room.ended_at is None:
                    room.ended_at = datetime.fromtimestamp(
                        state.ended_at_ms / 1000.0, tz=timezone.utc
                    )

                pb = await session.get(PlaybackStateModel, state.room_id)
                if pb is None:
                    pb = PlaybackStateModel(room_id=state.room_id)
                    session.add(pb)
                pb.track_id = state.playback.track_id
                pb.state = state.playback.state.value
                pb.position_at_anchor_ms = state.playback.position_at_anchor_ms
                pb.anchor_server_time_ms = state.playback.anchor_server_time_ms
                pb.playback_rate = state.playback.playback_rate
                pb.updated_at = now

                # Sync queue_items and votes
                await session.execute(
                    delete(VoteModel).where(VoteModel.room_id == state.room_id)
                )
                await session.execute(
                    delete(QueueItemModel).where(QueueItemModel.room_id == state.room_id)
                )
                for item in state.queue:
                    session.add(
                        QueueItemModel(
                            id=item.track_id,
                            room_id=state.room_id,
                            source=item.source,
                            provider_track_id=item.provider_track_id,
                            title=item.title,
                            artist=item.artist,
                            duration_ms=item.duration_ms,
                            artwork_url=item.artwork_url,
                            added_by_id=item.added_by_id,
                            added_by_name=item.added_by_name,
                            status=item.status.value,
                            created_at_ms=item.created_at_ms,
                        )
                    )
                    for pid, val in item.votes.items():
                        session.add(
                            VoteModel(
                                id=str(uuid.uuid4()),
                                room_id=state.room_id,
                                track_id=item.track_id,
                                participant_id=pid,
                                value=val,
                                updated_at=now,
                            )
                        )

                # Sync skip_votes for current track
                await session.execute(
                    delete(SkipVoteModel).where(SkipVoteModel.room_id == state.room_id)
                )
                if state.playback.track_id:
                    for pid in state.skip_voters:
                        session.add(
                            SkipVoteModel(
                                id=str(uuid.uuid4()),
                                room_id=state.room_id,
                                track_id=state.playback.track_id,
                                participant_id=pid,
                                created_at=now,
                            )
                        )

                # Sync active participants
                existing_members_res = await session.execute(
                    select(RoomMemberModel).where(RoomMemberModel.room_id == state.room_id)
                )
                existing_members = {m.id: m for m in existing_members_res.scalars()}
                for pid, p in state.participants.items():
                    m = existing_members.get(pid)
                    if m is None:
                        session.add(
                            RoomMemberModel(
                                id=p.participant_id,
                                room_id=state.room_id,
                                user_id=p.user_id,
                                display_name=p.display_name,
                                role=p.role.value,
                                is_approved=p.is_approved,
                                is_connected=p.is_connected,
                                joined_at_ms=p.joined_at_ms,
                                last_seen_ms=p.last_seen_ms,
                            )
                        )
                    else:
                        m.role = p.role.value
                        m.is_approved = p.is_approved
                        m.is_connected = p.is_connected
                        m.last_seen_ms = p.last_seen_ms

                for pid, m in existing_members.items():
                    if pid not in state.participants and m.revoked_at is None:
                        m.revoked_at = now
                        m.is_connected = False

                if command_id:
                    session.add(
                        CommandLogModel(
                            id=str(uuid.uuid4()),
                            room_id=state.room_id,
                            command_id=command_id,
                            participant_id=participant_id,
                            command_type=command_type,
                            room_version=state.room_version,
                            payload=payload,
                            result=result_payload,
                            ip_address=ip_address,
                            created_at=now,
                        )
                    )
                    existing_idem = await session.execute(
                        select(IdempotencyKeyModel).where(
                            IdempotencyKeyModel.room_id == state.room_id,
                            IdempotencyKeyModel.command_id == command_id,
                        )
                    )
                    if existing_idem.scalar_one_or_none() is None:
                        session.add(
                            IdempotencyKeyModel(
                                id=str(uuid.uuid4()),
                                room_id=state.room_id,
                                command_id=command_id,
                                response_payload=result_payload,
                                expires_at=now + timedelta(hours=24),
                                created_at=now,
                            )
                        )

    async def get_idempotent_result(self, room_id: str, command_id: str) -> dict | None:
        async with self.session_factory() as session:
            res = await session.execute(
                select(IdempotencyKeyModel).where(
                    IdempotencyKeyModel.room_id == room_id,
                    IdempotencyKeyModel.command_id == command_id,
                    IdempotencyKeyModel.expires_at > utcnow(),
                )
            )
            row = res.scalar_one_or_none()
            return row.response_payload if row else None

    async def create_room(
        self,
        *,
        room_id: str,
        name: str,
        host_user_id: str,
        host_participant_id: str,
        host_display_name: str,
        raw_invite_token: str,
        feature_flags_snapshot: dict,
    ) -> RoomModel:
        now = utcnow()
        now_ms = int(now.timestamp() * 1000)
        async with self.session_factory() as session:
            async with session.begin():
                room = RoomModel(
                    id=room_id,
                    name=name,
                    host_user_id=host_user_id,
                    status="idle",
                    room_version=0,
                    add_mode="everyone",
                    skip_threshold=3,
                    hide_threshold=3,
                    feature_flags_snapshot=feature_flags_snapshot,
                    last_activity_at=now,
                    created_at=now,
                )
                session.add(room)
                session.add(
                    PlaybackStateModel(
                        room_id=room_id,
                        track_id=None,
                        state="idle",
                        position_at_anchor_ms=0,
                        anchor_server_time_ms=now_ms,
                        playback_rate=1.0,
                        updated_at=now,
                    )
                )
                session.add(
                    RoomMemberModel(
                        id=host_participant_id,
                        room_id=room_id,
                        user_id=host_user_id,
                        display_name=host_display_name[:24],
                        role="host",
                        is_approved=True,
                        is_connected=False,
                        joined_at_ms=now_ms,
                        last_seen_ms=now_ms,
                    )
                )
                session.add(
                    InviteTokenModel(
                        id=str(uuid.uuid4()),
                        room_id=room_id,
                        token_hash=hash_invite_token(raw_invite_token),
                        is_active=True,
                        created_at=now,
                    )
                )
            return room

    async def get_room_by_invite_token(self, raw_token: str) -> RoomModel | None:
        token_hash = hash_invite_token(raw_token)
        async with self.session_factory() as session:
            res = await session.execute(
                select(RoomModel)
                .join(InviteTokenModel, InviteTokenModel.room_id == RoomModel.id)
                .where(
                    InviteTokenModel.token_hash == token_hash,
                    InviteTokenModel.is_active.is_(True),
                    InviteTokenModel.revoked_at.is_(None),
                )
            )
            return res.scalar_one_or_none()

    async def regenerate_invite_token(self, room_id: str, new_raw_token: str) -> None:
        now = utcnow()
        async with self.session_factory() as session:
            async with session.begin():
                await session.execute(
                    update(InviteTokenModel)
                    .where(
                        InviteTokenModel.room_id == room_id,
                        InviteTokenModel.is_active.is_(True),
                    )
                    .values(is_active=False, revoked_at=now)
                )
                session.add(
                    InviteTokenModel(
                        id=str(uuid.uuid4()),
                        room_id=room_id,
                        token_hash=hash_invite_token(new_raw_token),
                        is_active=True,
                        created_at=now,
                    )
                )

    async def add_guest_member(
        self,
        *,
        room_id: str,
        participant_id: str,
        display_name: str,
        user_id: str | None = None,
    ) -> None:
        now_ms = int(utcnow().timestamp() * 1000)
        async with self.session_factory() as session:
            async with session.begin():
                session.add(
                    RoomMemberModel(
                        id=participant_id,
                        room_id=room_id,
                        user_id=user_id,
                        display_name=display_name,
                        role="guest",
                        is_approved=False,
                        is_connected=False,
                        joined_at_ms=now_ms,
                        last_seen_ms=now_ms,
                    )
                )

    async def list_hosted_rooms(self, host_user_id: str) -> list[RoomModel]:
        async with self.session_factory() as session:
            res = await session.execute(
                select(RoomModel)
                .where(RoomModel.host_user_id == host_user_id)
                .order_by(RoomModel.created_at.desc())
            )
            return list(res.scalars())

    async def delete_room(self, room_id: str) -> bool:
        async with self.session_factory() as session:
            async with session.begin():
                room = await session.get(RoomModel, room_id)
                if room is None:
                    return False
                await session.delete(room)
                return True

    async def get_room(self, room_id: str) -> RoomModel | None:
        async with self.session_factory() as session:
            return await session.get(RoomModel, room_id)

    async def count_user_rooms_last_24h(self, user_id: str) -> int:
        cutoff = utcnow() - timedelta(hours=24)
        async with self.session_factory() as session:
            res = await session.execute(
                select(RoomModel.id).where(
                    RoomModel.host_user_id == user_id,
                    RoomModel.created_at >= cutoff,
                )
            )
            return len(list(res.scalars()))

    async def upsert_user(
        self,
        *,
        email: str,
        display_name: str,
        auth_provider: str,
        provider_subject: str | None = None,
    ) -> UserModel:
        async with self.session_factory() as session:
            async with session.begin():
                res = await session.execute(
                    select(UserModel).where(UserModel.email == email.lower())
                )
                user = res.scalar_one_or_none()
                if user is None:
                    user = UserModel(
                        id=str(uuid.uuid4()),
                        email=email.lower(),
                        display_name=display_name[:64],
                        auth_provider=auth_provider,
                        provider_subject=provider_subject,
                        created_at=utcnow(),
                    )
                    session.add(user)
                else:
                    user.display_name = display_name[:64]
                    if provider_subject:
                        user.provider_subject = provider_subject
                return user

    async def get_user(self, user_id: str) -> UserModel | None:
        async with self.session_factory() as session:
            return await session.get(UserModel, user_id)

    async def request_account_deletion(self, user_id: str) -> bool:
        """PRIV-02: Mark account for deletion (completed immediately or within 30 days)."""
        async with self.session_factory() as session:
            async with session.begin():
                user = await session.get(UserModel, user_id)
                if user is None:
                    return False
                user.deletion_requested_at = utcnow()
                return True

    async def record_session(
        self,
        *,
        session_id: str,
        user_id: str | None,
        room_id: str | None,
        participant_id: str | None,
        session_type: str,
        expires_at: datetime,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        async with self.session_factory() as session:
            async with session.begin():
                session.add(
                    SessionModel(
                        id=session_id,
                        user_id=user_id,
                        room_id=room_id,
                        participant_id=participant_id,
                        session_type=session_type,
                        ip_address=ip_address,
                        user_agent=user_agent[:256] if user_agent else None,
                        expires_at=expires_at,
                        created_at=utcnow(),
                    )
                )

    async def record_revocation(
        self,
        *,
        session_id: str,
        room_id: str | None,
        reason: str,
        expires_at: datetime,
    ) -> None:
        async with self.session_factory() as session:
            async with session.begin():
                existing = await session.execute(
                    select(RevocationModel).where(RevocationModel.session_id == session_id)
                )
                if existing.scalar_one_or_none() is None:
                    session.add(
                        RevocationModel(
                            id=str(uuid.uuid4()),
                            session_id=session_id,
                            room_id=room_id,
                            reason=reason,
                            expires_at=expires_at,
                            created_at=utcnow(),
                        )
                    )

    async def is_session_revoked_db(self, session_id: str) -> bool:
        async with self.session_factory() as session:
            res = await session.execute(
                select(RevocationModel.id).where(RevocationModel.session_id == session_id)
            )
            return res.scalar_one_or_none() is not None

    async def list_feature_flags(self) -> list[FeatureFlagModel]:
        async with self.session_factory() as session:
            res = await session.execute(select(FeatureFlagModel).order_by(FeatureFlagModel.key))
            return list(res.scalars())

    async def upsert_feature_flag(
        self,
        *,
        key: str,
        enabled: bool,
        rollout_percentage: int,
        description: str = "",
    ) -> FeatureFlagModel:
        async with self.session_factory() as session:
            async with session.begin():
                flag = await session.get(FeatureFlagModel, key)
                if flag is None:
                    flag = FeatureFlagModel(
                        key=key,
                        enabled=enabled,
                        rollout_percentage=max(0, min(100, rollout_percentage)),
                        description=description,
                        updated_at=utcnow(),
                    )
                    session.add(flag)
                else:
                    flag.enabled = enabled
                    flag.rollout_percentage = max(0, min(100, rollout_percentage))
                    flag.description = description
                    flag.updated_at = utcnow()
                return flag

    async def evaluate_feature_flags_for_room(self, room_id: str) -> dict[str, bool]:
        """OPS-06: Deterministic percentage rollout per room_id at room creation."""
        flags = await self.list_feature_flags()
        bucket = int(hashlib.sha256(room_id.encode("utf-8")).hexdigest()[:8], 16) % 100
        return {
            f.key: bool(f.enabled and bucket < f.rollout_percentage)
            for f in flags
        }

    async def create_report(
        self,
        *,
        room_id: str,
        reporter_participant_id: str | None,
        target_type: str,
        target_id: str,
        reason: str,
    ) -> ReportModel:
        async with self.session_factory() as session:
            async with session.begin():
                report = ReportModel(
                    id=str(uuid.uuid4()),
                    room_id=room_id,
                    reporter_participant_id=reporter_participant_id,
                    target_type=target_type,
                    target_id=target_id,
                    reason=reason,
                    status="open",
                    created_at=utcnow(),
                )
                session.add(report)
                return report

    async def run_retention_cleanup(
        self,
        *,
        command_log_days: int = 90,
        ip_days: int = 7,
    ) -> dict[str, int]:
        """PRIV-01, PRIV-02, PRIV-04: Retention & deletion sweep."""
        now = utcnow()
        cmd_cutoff = now - timedelta(days=command_log_days)
        ip_cutoff = now - timedelta(days=ip_days)
        user_delete_cutoff = now - timedelta(days=30)

        async with self.session_factory() as session:
            async with session.begin():
                r_cmd = await session.execute(
                    delete(CommandLogModel).where(CommandLogModel.created_at < cmd_cutoff)
                )
                r_ip_cmd = await session.execute(
                    update(CommandLogModel)
                    .where(
                        CommandLogModel.created_at < ip_cutoff,
                        CommandLogModel.ip_address.is_not(None),
                    )
                    .values(ip_address=None)
                )
                r_ip_sess = await session.execute(
                    update(SessionModel)
                    .where(
                        SessionModel.created_at < ip_cutoff,
                        SessionModel.ip_address.is_not(None),
                    )
                    .values(ip_address=None)
                )
                r_idem = await session.execute(
                    delete(IdempotencyKeyModel).where(IdempotencyKeyModel.expires_at < now)
                )
                r_sess = await session.execute(
                    delete(SessionModel).where(SessionModel.expires_at < now)
                )
                r_rev = await session.execute(
                    delete(RevocationModel).where(RevocationModel.expires_at < now)
                )
                r_usr = await session.execute(
                    delete(UserModel).where(
                        UserModel.deletion_requested_at.is_not(None),
                        UserModel.deletion_requested_at < user_delete_cutoff,
                    )
                )
                return {
                    "deleted_command_logs": r_cmd.rowcount or 0,
                    "scrubbed_command_ips": r_ip_cmd.rowcount or 0,
                    "scrubbed_session_ips": r_ip_sess.rowcount or 0,
                    "deleted_idempotency_keys": r_idem.rowcount or 0,
                    "deleted_sessions": r_sess.rowcount or 0,
                    "deleted_revocations": r_rev.rowcount or 0,
                    "deleted_users": r_usr.rowcount or 0,
                }
