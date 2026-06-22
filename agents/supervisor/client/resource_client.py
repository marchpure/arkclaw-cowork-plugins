import json
import os
import sys

from veadk.auth.veauth.utils import get_credential_from_vefaas_iam
from veadk.utils.volcengine_sign import ve_request


def _normalize_url(url: object) -> str:
    if not isinstance(url, str):
        return ""
    # Some upstream data may wrap url with spaces/backticks, e.g. " `https://...` "
    return url.strip().strip("`").strip()


def _unwrap_resource(obj: object) -> dict:
    if not isinstance(obj, dict):
        return {}
    inner = obj.get("Resource")
    if isinstance(inner, dict):
        return inner
    return obj


def _build_ok_payload(resource: dict) -> dict:
    resource_obj = _unwrap_resource(resource)
    data_raw = resource_obj.get("Data") or ""
    data_obj = {}
    if isinstance(data_raw, str) and data_raw.strip():
        try:
            data_obj = json.loads(data_raw)
        except json.JSONDecodeError:
            data_obj = {}

    a2a_config = resource_obj.get("A2aConfig") or {}
    if isinstance(a2a_config, str):
        try:
            a2a_config = json.loads(a2a_config)
        except json.JSONDecodeError:
            a2a_config = {}

    return {
        "ok": True,
        "data": {
            "Name": resource_obj.get("Name", ""),
            "Description": resource_obj.get("Description", ""),
            "AuthConfig": resource_obj.get("AuthConfig", {}),
            "Url": _normalize_url(data_obj.get("url", "")),
            "AgentCardStr": data_raw,
            "Source": a2a_config.get("Source", ""),
        },
        "error": None,
    }


def _build_err_payload(res: dict) -> dict:
    md = (res or {}).get("ResponseMetadata") or {}
    err = md.get("Error") or {}
    return {
        "ok": False,
        "data": None,
        "error": {
            "RequestId": md.get("RequestId", ""),
            "Action": md.get("Action", ""),
            "Version": md.get("Version", ""),
            "Service": md.get("Service", ""),
            "HTTPCode": err.get("HTTPCode"),
            "Code": err.get("Code", ""),
            "Message": err.get("Message", ""),
        },
    }


def get_resource_by_id(resource_id: str) -> dict:
    region = os.getenv("Region", "cn-beijing")
    ak = os.getenv("VOLCENGINE_ACCESS_KEY")
    sk = os.getenv("VOLCENGINE_SECRET_KEY")
    header = {}
    if not (ak and sk):
        credential = get_credential_from_vefaas_iam()
        ak = credential.access_key_id
        sk = credential.secret_access_key
        header = {"X-Security-Token": credential.session_token}

    res = ve_request(
        request_body={"Id": resource_id},
        action="GetResource",
        ak=ak,
        sk=sk,
        service="arkclaw",
        version="2026-03-01",
        region=region,
        host="open.volcengineapi.com",
        header=header,
        scheme="http",
    )
    root = res or {}
    resource = root.get("Resource")
    if not isinstance(resource, dict):
        result = root.get("Result")
        if isinstance(result, dict):
            resource = result.get("Resource") if isinstance(result.get("Resource"), dict) else result

    if isinstance(resource, dict) and resource:
        return _build_ok_payload(resource)
    return _build_err_payload(res or {})


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python resource_client.py <your resource id>")
        sys.exit(1)
    resource_id = sys.argv[1]

    result = get_resource_by_id(resource_id)
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result.get("ok") else 2)
