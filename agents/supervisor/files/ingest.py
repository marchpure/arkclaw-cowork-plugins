from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .chunker import chunk_document
from .errors import FileParserError
from .index import ChunkIndex
from .models import (
    FileACL,
    FileLifecycleState,
    FileRecord,
    build_file_id,
    build_idriver_path,
    default_expires_at,
    sha256_of,
)
from .parser import ParserRegistry
from .store import FileMetadataStore


@dataclass(frozen=True)
class UploadResult:
    record: FileRecord


@dataclass
class FileIngestService:
    """Coordinates: write metadata → parse → chunk → index → state transition."""

    metadata_store: FileMetadataStore
    parser_registry: ParserRegistry
    chunk_index: ChunkIndex
    idriver_root: str = "/idriver"
    default_ttl_days: int = 30

    def register_upload(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        name: str,
        mime_type: str,
        data: bytes,
        share_scope: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> UploadResult:
        """Persist file metadata for an upload. Bytes are NOT written here —
        the caller is responsible for putting them at `record.idriver_path`.
        Returns the new FileRecord in `UPLOADED` state.
        """
        file_id = build_file_id()
        sha = sha256_of(data)
        acl = FileACL(
            owner_user_id=user_id,
            account_id=account_id,
            share_scope=_share_scope_or_default(share_scope),
        )
        record = FileRecord(
            file_id=file_id,
            name=name,
            mime_type=mime_type,
            size_bytes=len(data),
            sha256=sha,
            idriver_path=build_idriver_path(
                root=self.idriver_root,
                account_id=account_id,
                user_id=user_id,
                file_id=file_id,
                name=name,
            ),
            acl=acl,
            session_id=session_id,
            metadata=dict(metadata or {}),
        )
        # Hard-bound lifecycle TTL so the workspace index doesn't accumulate
        # forever on uploads people forgot about.
        object.__setattr__(
            record,
            "lifecycle",
            record.lifecycle.__class__(
                state=record.lifecycle.state,
                created_at=record.lifecycle.created_at,
                updated_at=record.lifecycle.updated_at,
                expires_at=default_expires_at(self.default_ttl_days),
            ),
        )
        self.metadata_store.put(record)
        return UploadResult(record=record)

    async def parse_and_index(
        self,
        *,
        account_id: str,
        user_id: str,
        file_id: str,
        raw_bytes: bytes | None = None,
    ) -> FileRecord:
        """Run the parser on a previously-registered upload and write the
        resulting chunks into the workspace index. Returns the updated record.
        """
        record = self.metadata_store.get(file_id=file_id, account_id=account_id, user_id=user_id)
        record = self.metadata_store.transition(
            file_id=file_id,
            account_id=account_id,
            user_id=user_id,
            new_state=FileLifecycleState.PARSING,
        )
        try:
            document = await self.parser_registry.parse(
                mime_type=record.mime_type,
                idriver_path=record.idriver_path,
                raw_bytes=raw_bytes,
            )
        except FileParserError as exc:
            return self.metadata_store.transition(
                file_id=file_id,
                account_id=account_id,
                user_id=user_id,
                new_state=FileLifecycleState.PARSE_FAILED,
                parse_error=exc.message,
            )
        except Exception as exc:
            return self.metadata_store.transition(
                file_id=file_id,
                account_id=account_id,
                user_id=user_id,
                new_state=FileLifecycleState.PARSE_FAILED,
                parse_error=str(exc),
            )

        chunks = chunk_document(file_id=file_id, document=document)
        self.chunk_index.upsert(
            account_id=account_id,
            user_id=user_id,
            chunks=chunks,
            session_id=record.session_id,
        )
        record = self.metadata_store.transition(
            file_id=file_id,
            account_id=account_id,
            user_id=user_id,
            new_state=FileLifecycleState.INDEXED,
        )
        return record

    def delete(
        self,
        *,
        account_id: str,
        user_id: str,
        file_id: str,
    ) -> FileRecord:
        record = self.metadata_store.soft_delete(file_id=file_id, account_id=account_id, user_id=user_id)
        self.chunk_index.delete_file(account_id=account_id, file_id=file_id)
        return record


def _share_scope_or_default(value: str | None):
    from .models import FileShareScope

    if not value:
        return FileShareScope.PRIVATE
    try:
        return FileShareScope(value)
    except ValueError as exc:
        raise ValueError(f"invalid share_scope {value!r}") from exc


__all__ = ["FileIngestService", "UploadResult"]
