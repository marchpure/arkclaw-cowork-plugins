"""Wraps the parse+index pipeline so it can run as a sandbox skill.

This lets long-running parses live inside the existing Sandbox closure
(retry / cancel / artifact / audit) instead of blocking the upload handler.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sandbox.models import SandboxArtifact, SandboxJobSpec

from .ingest import FileIngestService


@dataclass
class ParseFileSkill:
    """A SkillHandler-compatible callable (`async (spec) -> (exit, msg, artifacts)`)."""

    ingest: FileIngestService

    async def __call__(self, spec: SandboxJobSpec):
        inputs = spec.inputs or {}
        file_id = str(inputs.get("file_id") or "").strip()
        if not file_id:
            return 1, "missing inputs.file_id", []
        try:
            record = await self.ingest.parse_and_index(
                account_id=spec.account_id,
                user_id=spec.user_id,
                file_id=file_id,
            )
        except Exception as exc:
            return 1, f"parse_file_v1 failed: {exc}", []
        message = f"file_id={record.file_id} state={record.lifecycle.state.value} " f"size_bytes={record.size_bytes}"
        artifact = SandboxArtifact(
            artifact_id=uuid.uuid4().hex,
            kind="json",
            name="parse_result.json",
            idriver_path=f"{record.idriver_path}.parsed.json",
            size_bytes=0,
            sha256="",
            mime_type="application/json",
            metadata={
                "file_id": record.file_id,
                "state": record.lifecycle.state.value,
                "parse_error": record.lifecycle.parse_error,
            },
        )
        return 0, message, [artifact]


def register_parse_skill(client, ingest: FileIngestService) -> None:
    """Convenience: register the skill on an `InMemorySandboxClient` instance."""
    client.register("parse_file_v1", ParseFileSkill(ingest=ingest))
