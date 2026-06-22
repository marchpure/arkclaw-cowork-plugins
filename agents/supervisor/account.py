import os
import re
from dataclasses import dataclass
from typing import Any

_ACCOUNT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_USER_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}$")
_ACCOUNT_HEADER_NAMES = (
    "x-account-id",
    "x-tenant-id",
    "x-arkclaw-account-id",
)
_USER_HEADER_NAMES = (
    "x-user-id",
    "x-arkclaw-user-id",
)


class TenantValidationError(ValueError):
    code = 400


class TenantAccessError(PermissionError):
    code = 403


@dataclass(frozen=True)
class TenantIdentity:
    account_id: str
    user_id: str
    account_source: str
    user_source: str


def _env_flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def validate_account_id(account_id: Any) -> str:
    value = "" if account_id is None else str(account_id).strip()
    if not value:
        raise TenantValidationError("accountId is required.")
    if not _ACCOUNT_ID_PATTERN.fullmatch(value):
        raise TenantValidationError("accountId contains illegal characters or is too long.")
    return value


def validate_user_id(user_id: Any) -> str:
    value = "" if user_id is None else str(user_id).strip()
    if not value:
        raise TenantValidationError("userId is required.")
    if not _USER_ID_PATTERN.fullmatch(value):
        raise TenantValidationError("userId contains illegal characters or is too long.")
    return value


def resolve_account_id(account_id: Any = "") -> str:
    value = "" if account_id is None else str(account_id).strip()
    if value:
        return validate_account_id(value)
    env_value = (os.getenv("ACCOUNT_ID") or "").strip()
    return validate_account_id(env_value) if env_value else ""


def _header_value(request: Any, names: tuple[str, ...]) -> str:
    headers = getattr(request, "headers", {}) or {}
    for name in names:
        value = headers.get(name) if hasattr(headers, "get") else None
        if value:
            return str(value).strip()
    return ""


def _strict_identity_required() -> bool:
    # 多租户服务默认要求可信身份由网关/认证层注入。
    # 本地脚本会显式关闭该开关，避免 smoke test 必须带认证头。
    return _env_flag("SUPERVISOR_REQUIRE_TRUSTED_IDENTITY", True)


def resolve_tenant_identity(
    request: Any,
    *,
    account_id: Any = "",
    user_id: Any = "",
) -> TenantIdentity:
    request_account_id = "" if account_id is None else str(account_id).strip()
    request_user_id = "" if user_id is None else str(user_id).strip()
    trusted_account_id = _header_value(request, _ACCOUNT_HEADER_NAMES)
    trusted_user_id = _header_value(request, _USER_HEADER_NAMES)
    env_account_id = (os.getenv("ACCOUNT_ID") or "").strip()
    env_user_id = (os.getenv("USER_ID") or os.getenv("SUPERVISOR_USER_ID") or "").strip()
    require_trusted = _strict_identity_required()

    if trusted_account_id:
        resolved_account_id = validate_account_id(trusted_account_id)
        account_source = "header"
        if request_account_id and validate_account_id(request_account_id) != resolved_account_id:
            raise TenantAccessError("request accountId does not match trusted tenant identity.")
    elif env_account_id:
        resolved_account_id = validate_account_id(env_account_id)
        account_source = "env"
        if request_account_id and validate_account_id(request_account_id) != resolved_account_id:
            raise TenantAccessError("request accountId does not match configured tenant identity.")
    elif require_trusted:
        raise TenantAccessError("trusted account identity is required.")
    else:
        resolved_account_id = validate_account_id(request_account_id)
        account_source = "request"

    if trusted_user_id:
        resolved_user_id = validate_user_id(trusted_user_id)
        user_source = "header"
        if request_user_id and validate_user_id(request_user_id) != resolved_user_id:
            raise TenantAccessError("request userId does not match trusted user identity.")
    elif env_user_id:
        resolved_user_id = validate_user_id(env_user_id)
        user_source = "env"
        if request_user_id and validate_user_id(request_user_id) != resolved_user_id:
            raise TenantAccessError("request userId does not match configured user identity.")
    elif require_trusted:
        raise TenantAccessError("trusted user identity is required.")
    else:
        resolved_user_id = validate_user_id(request_user_id)
        user_source = "request"

    return TenantIdentity(
        account_id=resolved_account_id,
        user_id=resolved_user_id,
        account_source=account_source,
        user_source=user_source,
    )
