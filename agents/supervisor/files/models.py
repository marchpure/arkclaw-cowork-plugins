from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any


class FileShareScope(str, Enum):
    PRIVATE = "private"  # only owner_user_id
    PROJECT = "project"  # owner + named collaborators in same account
    ACCOUNT = "account"  # entire account/tenant
    PUBLIC = "public"  # cross-account (admin-only, opt-in)


class FileLifecycleState(str, Enum):
    UPLOADED = "uploaded"  # bytes landed in iDriver, parser not yet run
    PARSING = "parsing"  # parse_file skill in flight
    INDEXED = "indexed"  # chunks searchable
    PARSE_FAILED = "parse_failed"
    SOFT_DELETED = "soft_deleted"
    PURGED = "purged"


@dataclass(frozen=True)
class FileACL:
    owner_user_id: str
    account_id: str
    share_scope: FileShareScope = FileShareScope.PRIVATE
    project_id: str = ""
    shared_user_ids: tuple[str, ...] = ()
    shared_account_ids: tuple[str, ...] = ()

    def can_access(self, *, account_id: str, user_id: str) -> bool:
        if account_id != self.account_id and self.share_scope != FileShareScope.PUBLIC:
            if account_id not in self.shared_account_ids:
                return False
        if self.share_scope == FileShareScope.PRIVATE:
            return user_id == self.owner_user_id
        if self.share_scope == FileShareScope.PROJECT:
            return user_id == self.owner_user_id or user_id in self.shared_user_ids
        # ACCOUNT and PUBLIC: account/cross-account already checked above
        return True


@dataclass(frozen=True)
class FileLifecycle:
    state: FileLifecycleState = FileLifecycleState.UPLOADED
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    expires_at: datetime | None = None
    deleted_at: datetime | None = None
    parse_error: str = ""

    def with_state(
        self,
        state: FileLifecycleState,
        *,
        parse_error: str = "",
        deleted_at: datetime | None = None,
    ) -> "FileLifecycle":
        return FileLifecycle(
            state=state,
            created_at=self.created_at,
            updated_at=datetime.now(timezone.utc),
            expires_at=self.expires_at,
            deleted_at=deleted_at or self.deleted_at,
            parse_error=parse_error or self.parse_error,
        )


@dataclass(frozen=True)
class FileRecord:
    file_id: str
    name: str
    mime_type: str
    size_bytes: int
    sha256: str
    idriver_path: str
    acl: FileACL
    lifecycle: FileLifecycle = field(default_factory=FileLifecycle)
    session_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def is_active(self) -> bool:
        return self.lifecycle.state in {
            FileLifecycleState.UPLOADED,
            FileLifecycleState.PARSING,
            FileLifecycleState.INDEXED,
        }


def build_file_id() -> str:
    return uuid.uuid4().hex


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_idriver_path(*, root: str, account_id: str, user_id: str, file_id: str, name: str) -> str:
    """Canonical iDriver path: /<root>/<account>/<user>/files/<file_id>/<name>.

    Uploader writes the bytes here; downstream sandbox skills are passed this
    path verbatim and must not escape it.
    """
    safe_name = name.replace("/", "_").replace("\\", "_") or "blob"
    base = root.rstrip("/")
    return f"{base}/{account_id}/{user_id}/files/{file_id}/{safe_name}"


def default_expires_at(ttl_days: int = 30) -> datetime:
    return datetime.now(timezone.utc) + timedelta(days=ttl_days)
