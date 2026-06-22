from __future__ import annotations


class FileLayerError(Exception):
    code: str = "files_error"

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = dict(details or {})


class FileNotFound(FileLayerError):
    code = "files_not_found"


class FilePermissionDenied(FileLayerError):
    code = "files_permission_denied"


class FileLifecycleError(FileLayerError):
    code = "files_lifecycle_error"


class FileParserError(FileLayerError):
    code = "files_parser_error"


class FileIndexError(FileLayerError):
    code = "files_index_error"
