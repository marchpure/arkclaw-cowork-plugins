"""OpenAI-compatible vision LLM describer (Volcano ARK Doubao / GPT-4V / …).

Plugs the `MultimodalDescriber` Protocol over any OpenAI-style
`chat/completions` endpoint that accepts the multimodal message schema:

    {
      "role": "user",
      "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}},
        {"type": "text",       "text":    "<hint>"}
      ]
    }

The default base URL points at Volcano ARK (already configured via
`MODEL_AGENT_API_BASE` in `.env.example`), but any provider with the
same schema works — the env knob is the only thing you change.

Returned `MultimodalDescription.is_ocr=False` because the model can
caption + reason about charts, not just transcribe text. Downstream
chunking + indexing treats the description as a normal text body.

Failure modes (network / 4xx / no key) all surface as the empty
iterable so the multimodal adapter's `describer failed: …` envelope
still fires when something genuinely breaks — but missing key alone
should never crash; we route to `StubDescriber` upstream when no key
is configured.
"""

from __future__ import annotations

import base64
import logging
import os
from dataclasses import dataclass, field
from typing import Iterable

import httpx
from files import FileRecord

from .adapter import MultimodalDescriber, MultimodalDescription

logger = logging.getLogger("arkclaw.multimodal.vision")


def _read_bytes(record: FileRecord, raw_bytes: bytes | None) -> bytes | None:
    if raw_bytes:
        return raw_bytes
    path = record.idriver_path
    if not path:
        return None
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError as exc:
        logger.warning("vision describer: failed to read %s: %s", path, exc)
        return None


def _default_prompt(hint: str) -> str:
    # Bilingual default — Doubao/GPT-4V handle either; sticking to Chinese
    # because the console's primary user persona is zh-CN. Hint preserved
    # verbatim so the user's exact question reaches the model.
    base = (
        "请仔细识别这张图片的内容：包含文字（OCR）、图表中的数据、表格、"
        "布局结构和任何重要的视觉特征。用中文输出，必要时分段。"
    )
    return f"{base}\n\n用户问题：{hint}" if hint else base


@dataclass
class OpenAIVisionDescriber(MultimodalDescriber):
    """Single-shot vision call returning one `MultimodalDescription`."""

    api_key: str
    base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    model: str = "doubao-1.5-vision-pro"
    # Some hosts cap base64 payloads or charge per byte — pre-encode size
    # check guards both. 8 MiB ≈ 6 MiB raw image, plenty for charts.
    max_bytes: int = 8 * 1024 * 1024
    timeout_seconds: float = 45.0
    # Optional extra headers (e.g. provider-specific tracing); kept open.
    extra_headers: dict[str, str] = field(default_factory=dict)

    async def describe(
        self,
        *,
        record: FileRecord,
        raw_bytes: bytes | None = None,
        hint: str = "",
    ) -> Iterable[MultimodalDescription]:
        data = _read_bytes(record, raw_bytes)
        if data is None:
            logger.warning(
                "vision describer: no bytes for file_id=%s mime_type=%s",
                record.file_id,
                record.mime_type,
            )
            return []
        if len(data) > self.max_bytes:
            logger.warning(
                "vision describer: file_id=%s exceeds max_bytes (%d > %d)",
                record.file_id,
                len(data),
                self.max_bytes,
            )
            return []

        mime = (record.mime_type or "image/png").split(";", 1)[0].strip() or "image/png"
        b64 = base64.b64encode(data).decode("ascii")
        data_url = f"data:{mime};base64,{b64}"

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": data_url}},
                    {"type": "text", "text": _default_prompt(hint)},
                ],
            }
        ]
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            **self.extra_headers,
        }
        url = f"{self.base_url.rstrip('/')}/chat/completions"

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(
                    url,
                    headers=headers,
                    json={"model": self.model, "messages": messages},
                )
        except Exception as exc:
            logger.warning(
                "vision describer: network failed file_id=%s model=%s err=%s",
                record.file_id,
                self.model,
                exc,
            )
            return []

        if response.status_code >= 400:
            # Capture the response body — truncated + with the most
            # common credential patterns redacted — so the user can see
            # *why* the model rejected the call (wrong model name, no
            # vision capability, quota, etc.) without enabling DEBUG.
            body = (response.text or "")[:512]
            for needle in (self.api_key,):
                if needle:
                    body = body.replace(needle, "<redacted>")
            logger.warning(
                "vision describer: http %s file_id=%s model=%s body=%s",
                response.status_code,
                record.file_id,
                self.model,
                body,
            )
            return []

        try:
            payload = response.json()
        except Exception as exc:
            logger.warning(
                "vision describer: non-json response file_id=%s model=%s err=%s",
                record.file_id,
                self.model,
                exc,
            )
            return []

        text = ""
        try:
            choices = payload.get("choices") or []
            if choices:
                msg = choices[0].get("message") or {}
                # Most servers return string content; some put a list of
                # parts. Coerce both into a single string.
                content = msg.get("content")
                if isinstance(content, str):
                    text = content.strip()
                elif isinstance(content, list):
                    parts = []
                    for item in content:
                        if isinstance(item, dict) and isinstance(item.get("text"), str):
                            parts.append(item["text"])
                    text = "\n".join(parts).strip()
        except Exception:
            text = ""

        if not text:
            logger.info("vision describer: empty response file_id=%s", record.file_id)
            return []

        return [
            MultimodalDescription(
                text=text,
                page=1,
                bbox=None,
                image_id=f"{record.file_id}-vision",
                is_ocr=False,
            )
        ]


def vision_describer_from_env() -> MultimodalDescriber | None:
    """Build a vision describer from env vars.

    Config resolution chain (first non-empty wins per slot):

      1. `MODEL_VISION_API_KEY / _API_BASE / _NAME`  — dedicated vision
         model config. Use this when the vision endpoint differs from the
         chat endpoint (most multi-tenant providers split them).
      2. `MODEL_AGENT_API_KEY / _API_BASE / _NAME`   — fallback to the
         primary chat config. Convenient when one ARK key + endpoint
         hosts both the chat AND vision models.
      3. Hard defaults — Volcano ARK base, `doubao-1.5-vision-pro` model
         name (override as needed).

    Returns None when no usable key is found OR when the key matches a
    known dev placeholder, so callers fall back to `StubDescriber` for
    offline / CI runs.
    """
    key = (os.getenv("MODEL_VISION_API_KEY") or os.getenv("MODEL_AGENT_API_KEY") or "").strip()
    if not key or key in {"local-dev-placeholder", "local-dev", "your-ark-key"}:
        return None
    base = (
        os.getenv("MODEL_VISION_API_BASE")
        or os.getenv("MODEL_AGENT_API_BASE")
        or "https://ark.cn-beijing.volces.com/api/v3"
    ).rstrip("/")
    # Vision model name almost always differs from the chat model name,
    # so we DON'T fall back to MODEL_AGENT_NAME here — picking the chat
    # model would 404 on every vision call. Default to a known Doubao
    # vision SKU instead and let the user override via env if they're on
    # a different provider or model family.
    model = (os.getenv("MODEL_VISION_NAME") or "doubao-1.5-vision-pro").strip()
    return OpenAIVisionDescriber(api_key=key, base_url=base, model=model)


__all__ = ["OpenAIVisionDescriber", "vision_describer_from_env"]
