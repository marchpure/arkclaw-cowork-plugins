from __future__ import annotations

from typing import Any

import jsonschema
from jsonschema import Draft202012Validator

from .errors import MCPInputValidationError


class MCPSchemaValidator:
    def validate_arguments(
        self,
        *,
        tool_name: str,
        schema: dict[str, Any],
        arguments: dict[str, Any],
    ) -> None:
        if not isinstance(schema, dict) or not schema:
            return  # no schema → skip
        try:
            Draft202012Validator.check_schema(schema)
        except jsonschema.SchemaError as exc:
            raise MCPInputValidationError(
                f"tool {tool_name!r} declares an invalid input schema: {exc.message}"
            ) from exc

        validator = Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(arguments), key=lambda e: e.path)
        if not errors:
            return
        first = errors[0]
        path = "/".join(str(part) for part in first.path) or "<root>"
        raise MCPInputValidationError(
            f"invalid arguments for {tool_name!r} at {path}: {first.message}",
            details={
                "tool": tool_name,
                "path": path,
                "validator": first.validator,
                "errors": [
                    {
                        "path": "/".join(str(part) for part in err.path) or "<root>",
                        "message": err.message,
                    }
                    for err in errors
                ],
            },
        )
