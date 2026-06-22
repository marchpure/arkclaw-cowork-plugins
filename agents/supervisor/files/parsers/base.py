from __future__ import annotations


class ParserDependencyMissing(Exception):
    """Raised by `make()` when a parser's optional library isn't installed."""

    def __init__(self, parser_name: str, library: str) -> None:
        self.parser_name = parser_name
        self.library = library
        self.message = f"{parser_name} unavailable: install '{library}' to enable it"
        super().__init__(self.message)


def _require(parser_name: str, library: str):
    """Lazy-import a module and surface a consistent error when it's missing."""
    import importlib

    try:
        return importlib.import_module(library)
    except ImportError as exc:
        raise ParserDependencyMissing(parser_name, library) from exc
