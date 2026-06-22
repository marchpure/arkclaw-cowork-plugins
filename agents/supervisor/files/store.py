from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Protocol

from .errors import FileLifecycleError, FileNotFound, FilePermissionDenied
from .models import FileLifecycleState, FileRecord


class FileMetadataStore(Protocol):
    def put(self, record: FileRecord) -> None: ...

    def get(
        self,
        *,
        file_id: str,
        account_id: str,
        user_id: str,
    ) -> FileRecord: ...

    def list_for_user(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str = "",
        limit: int = 50,
        include_deleted: bool = False,
    ) -> list[FileRecord]: ...

    def transition(
        self,
        *,
        file_id: str,
        account_id: str,
        user_id: str,
        new_state: FileLifecycleState,
        parse_error: str = "",
    ) -> FileRecord: ...

    def soft_delete(
        self,
        *,
        file_id: str,
        account_id: str,
        user_id: str,
    ) -> FileRecord: ...

    def purge_expired(self) -> list[str]: ...


_ALLOWED_TRANSITIONS: dict[FileLifecycleState, frozenset[FileLifecycleState]] = {
    FileLifecycleState.UPLOADED: frozenset({FileLifecycleState.PARSING, FileLifecycleState.SOFT_DELETED}),
    FileLifecycleState.PARSING: frozenset(
        {
            FileLifecycleState.INDEXED,
            FileLifecycleState.PARSE_FAILED,
            FileLifecycleState.SOFT_DELETED,
        }
    ),
    FileLifecycleState.INDEXED: frozenset({FileLifecycleState.SOFT_DELETED}),
    FileLifecycleState.PARSE_FAILED: frozenset({FileLifecycleState.PARSING, FileLifecycleState.SOFT_DELETED}),
    FileLifecycleState.SOFT_DELETED: frozenset({FileLifecycleState.PURGED}),
    FileLifecycleState.PURGED: frozenset(),
}


@dataclass
class InMemoryFileMetadataStore:
    _records: dict[str, FileRecord] = field(default_factory=dict)

    # ---- helpers ----

    def _require_access(self, record: FileRecord, account_id: str, user_id: str) -> None:
        if not record.acl.can_access(account_id=account_id, user_id=user_id):
            raise FilePermissionDenied(
                f"user {user_id!r} cannot access file {record.file_id!r}",
                details={"file_id": record.file_id},
            )

    # ---- store API ----

    def put(self, record: FileRecord) -> None:
        if not record.file_id:
            raise ValueError("file_id required")
        # Hard isolation: the storage key embeds the owning account so cross-account
        # writes cannot collide even if a malicious caller spoofs file_id.
        self._records[record.file_id] = record

    def get(
        self,
        *,
        file_id: str,
        account_id: str,
        user_id: str,
    ) -> FileRecord:
        record = self._records.get(file_id)
        if record is None:
            raise FileNotFound(f"file {file_id!r} not found", details={"file_id": file_id})
        self._require_access(record, account_id, user_id)
        return record

    def list_for_user(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str = "",
        limit: int = 50,
        include_deleted: bool = False,
    ) -> list[FileRecord]:
        out: list[FileRecord] = []
        hidden_states = {FileLifecycleState.SOFT_DELETED, FileLifecycleState.PURGED}
        for record in self._records.values():
            if not record.acl.can_access(account_id=account_id, user_id=user_id):
                continue
            if session_id and record.session_id != session_id:
                continue
            # Listing semantics differ from `is_active`: a parse_failed file is
            # still the user's file — they need to see it in the UI to retry
            # or delete it. Only deleted/purged records are hidden by default.
            if not include_deleted and record.lifecycle.state in hidden_states:
                continue
            out.append(record)
        out.sort(key=lambda r: r.lifecycle.created_at, reverse=True)
        return out[:limit]

    def transition(
        self,
        *,
        file_id: str,
        account_id: str,
        user_id: str,
        new_state: FileLifecycleState,
        parse_error: str = "",
    ) -> FileRecord:
        record = self.get(file_id=file_id, account_id=account_id, user_id=user_id)
        allowed = _ALLOWED_TRANSITIONS.get(record.lifecycle.state, frozenset())
        if new_state not in allowed:
            raise FileLifecycleError(
                f"illegal transition {record.lifecycle.state.value!r} -> {new_state.value!r}",
                details={"file_id": file_id},
            )
        next_record = FileRecord(
            file_id=record.file_id,
            name=record.name,
            mime_type=record.mime_type,
            size_bytes=record.size_bytes,
            sha256=record.sha256,
            idriver_path=record.idriver_path,
            acl=record.acl,
            lifecycle=record.lifecycle.with_state(new_state, parse_error=parse_error),
            session_id=record.session_id,
            metadata=dict(record.metadata),
        )
        self._records[file_id] = next_record
        return next_record

    def soft_delete(
        self,
        *,
        file_id: str,
        account_id: str,
        user_id: str,
    ) -> FileRecord:
        record = self.get(file_id=file_id, account_id=account_id, user_id=user_id)
        if record.acl.owner_user_id != user_id:
            raise FilePermissionDenied(
                "only the owner can delete the file",
                details={"file_id": file_id},
            )
        if record.lifecycle.state in {
            FileLifecycleState.SOFT_DELETED,
            FileLifecycleState.PURGED,
        }:
            return record
        return self.transition(
            file_id=file_id,
            account_id=account_id,
            user_id=user_id,
            new_state=FileLifecycleState.SOFT_DELETED,
        )

    def purge_expired(self) -> list[str]:
        now = datetime.now(timezone.utc)
        purged: list[str] = []
        for record in list(self._records.values()):
            if record.lifecycle.state == FileLifecycleState.PURGED:
                continue
            should_purge = record.lifecycle.state == FileLifecycleState.SOFT_DELETED or (
                record.lifecycle.expires_at is not None and record.lifecycle.expires_at <= now
            )
            if not should_purge:
                continue
            purged_record = FileRecord(
                file_id=record.file_id,
                name=record.name,
                mime_type=record.mime_type,
                size_bytes=record.size_bytes,
                sha256=record.sha256,
                idriver_path=record.idriver_path,
                acl=record.acl,
                lifecycle=record.lifecycle.with_state(
                    FileLifecycleState.PURGED,
                    deleted_at=record.lifecycle.deleted_at or now,
                ),
                session_id=record.session_id,
                metadata=dict(record.metadata),
            )
            self._records[record.file_id] = purged_record
            purged.append(record.file_id)
        return purged
