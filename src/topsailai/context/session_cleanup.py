"""Session lifecycle cleanup policy outside SQL storage (author: DawsonLin)."""

from datetime import datetime, timedelta

from topsailai.logger import logger
from topsailai.utils import env_tool
from topsailai.context.session_activity import ActivityState
from topsailai.ai_base.constants import SESSION_CATEGORY_AGENT_DRIVER

# Count gate: automatic retention runs only while counted sessions exceed this.
SESSION_RETENTION_LIMIT = 10000

# Age in days beyond which counted sessions become eligible for automatic retention.
SESSION_RETENTION_DAYS = 367

# Categories that never consume the retention budget and are never evicted by it.
RETENTION_EXCLUDED_CATEGORIES = frozenset({SESSION_CATEGORY_AGENT_DRIVER})


def _is_retention_excluded(session_row):
    """Return True when a row must not count toward the retention threshold."""
    return (getattr(session_row, "category", "") or "") in RETENTION_EXCLUDED_CATEGORIES


class HistoryCleanupManager:
    """Compose history storage with conservative whole-message retention."""

    def __init__(self, storage, activity_probe):
        """Keep storage and explicitly resolved local activity authority separate."""
        self.storage = storage
        self.activity_probe = activity_probe

    def __getattr__(self, name):
        """Delegate ordinary history operations, including summary pruning."""
        return getattr(self.storage, name)

    def _can_clean_message(self, msg_id):
        """Require stopped evidence for every owner, not just the oldest session."""
        sessions = self.storage.get_message_sessions(msg_id)
        if not sessions:
            return False
        for sid in sessions:
            home = self.storage.get_session_home(sid)
            if home is None or not self.activity_probe.can_clean(sid, home):
                return False
        return True

    def clean_messages(self, before_seconds):
        """Recheck all owners immediately before deleting each old message."""
        deleted = 0
        for msg_id in self.storage.list_cleanup_messages(before_seconds):
            if not self._can_clean_message(msg_id):
                continue
            if not self._can_clean_message(msg_id):
                continue
            count = self.storage.delete_cleanup_message(msg_id, before_seconds)
            deleted += count
            if count:
                logger.info("Deleted old message: msg_id=%s", msg_id)
        return deleted


class SessionCleanupManager:
    """Coordinate session cleanup without contaminating SQL primitives."""

    def __init__(self, storage, activity_probe):
        """Compose a database manager and the boundary-provided activity probe."""
        self.storage = storage
        self.activity_probe = activity_probe

    def _can_clean(self, session_id):
        """Resolve current database provenance before each owner observation."""
        rows = self.storage.list_sessions(sessions=[session_id])
        if not rows:
            return False
        return self.activity_probe.can_clean(session_id, rows[0].topsailai_home or "")

    def delete_session(self, session_id):
        """Preserve running/unknown owners and reverify before SQL deletion."""
        if not self._can_clean(session_id):
            return False
        if not self._can_clean(session_id):
            return False
        return self.storage.delete_session(session_id)

    def _retention_days(self):
        """Resolve the configured age in days, defaulting to the module default."""
        return env_tool.EnvReaderInstance.get(
            "TOPSAILAI_SESSION_RETENTION_DAYS",
            default=SESSION_RETENTION_DAYS,
            formatter=int,
        )

    def evict_sessions(self, new_id):
        """Check old counted rows once the count gate is exceeded.

        Sessions are never deleted by count alone: a counted population at or
        below the gate is left untouched, and rows above the gate are eligible
        only when they are older than the configured retention age. Protected
        owners keep the limit soft.
        """
        days = self._retention_days()
        if days <= 0:
            return
        sessions = self.storage.list_sessions(order_by="create_time")
        # Excluded categories never consume the retention budget, so they are
        # removed before the gate is computed and before candidates are
        # selected; otherwise a driver backlog would evict ordinary sessions.
        counted = [row for row in sessions if not _is_retention_excluded(row)]
        if len(counted) <= SESSION_RETENTION_LIMIT:
            return
        cutoff = datetime.now() - timedelta(days=days)
        candidates = [row for row in counted
                      if row.session_id != new_id and row.create_time < cutoff]
        by_home = {}
        for candidate in candidates:
            by_home.setdefault(candidate.topsailai_home or "", []).append(candidate.session_id)
        for home, session_ids in by_home.items():
            observations = self.activity_probe.observe_many(session_ids, home)
            for session_id in session_ids:
                if observations[session_id].state == ActivityState.STOPPED:
                    self.delete_session(session_id)

    def clean_sessions(self, before_seconds):
        """Select old rows while retaining the existing zero-seconds behavior."""
        if before_seconds == 0:
            return 0
        cutoff = datetime.now() - timedelta(seconds=before_seconds)
        candidates = self.storage.list_sessions(order_by="create_time")
        return sum(self.delete_session(row.session_id) for row in candidates
                   if row.create_time < cutoff)
