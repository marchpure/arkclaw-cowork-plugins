from __future__ import annotations


class SandboxError(Exception):
    code: str = "sandbox_error"

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = dict(details or {})


class SandboxPermissionDenied(SandboxError):
    code = "sandbox_permission_denied"


class SandboxValidationError(SandboxError):
    code = "sandbox_validation_failed"


class SandboxSubmitError(SandboxError):
    code = "sandbox_submit_failed"


class SandboxTimeout(SandboxError):
    code = "sandbox_timeout"


class SandboxCancelled(SandboxError):
    code = "sandbox_cancelled"


class SandboxJobFailed(SandboxError):
    code = "sandbox_job_failed"


class SandboxArtifactMissing(SandboxError):
    code = "sandbox_artifact_missing"
