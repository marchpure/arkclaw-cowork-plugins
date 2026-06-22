from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path

from loguru import logger

DEFAULT_LOG_FORMAT = (
    "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level:<8} | {process} | "
    "trace_id={extra[trace_id]} | {extra[name]} | {file}:{line} | {message}"
)

_SECRET_PATTERNS = (
    re.compile(
        r"(?i)(api[_-]?key|access[_-]?key|secret[_-]?key|authorization|token)(['\"]?\s*[:=]\s*['\"]?)[^,'\"\s}]+"
    ),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"\b(sk-[A-Za-z0-9_-]{8,})\b"),
)


def _redact_message(message: str) -> str:
    redacted = message
    for pattern in _SECRET_PATTERNS:
        if "Bearer" in pattern.pattern:
            redacted = pattern.sub(r"\1<redacted>", redacted)
        elif "sk-" in pattern.pattern:
            redacted = pattern.sub("sk-<redacted>", redacted)
        else:
            redacted = pattern.sub(r"\1\2<redacted>", redacted)
    return redacted


def _redact_record(record: dict) -> None:
    # 最后一层兜底：避免三方库或误用日志时把常见密钥形态写入文件。
    try:
        from observability import get_current_trace_id

        trace_id = get_current_trace_id() or "-"
    except Exception:
        trace_id = "-"
    record["extra"].setdefault("trace_id", trace_id)
    record["message"] = _redact_message(record["message"])


class _InterceptHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        frame, depth = logging.currentframe(), 2
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1

        try:
            from observability import get_current_trace_id

            trace_id = get_current_trace_id() or "-"
        except Exception:
            trace_id = "-"

        logger.opt(depth=depth, exception=record.exc_info).bind(
            name=record.name,
            trace_id=trace_id,
        ).log(level, record.getMessage())


def _env_flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _log_dir() -> Path:
    return Path(os.getenv("SUPERVISOR_LOG_DIR", "logs")).expanduser().resolve()


def configure_supervisor_logging() -> Path:
    """Configure project logging sinks.

    返回日志目录，便于启动脚本和测试确认日志落点。
    """

    log_dir = _log_dir()
    log_dir.mkdir(parents=True, exist_ok=True)

    level = os.getenv("SUPERVISOR_LOG_LEVEL", os.getenv("LOGGING_LEVEL", "INFO"))
    rotation = os.getenv("SUPERVISOR_LOG_ROTATION", "50 MB")
    retention = os.getenv("SUPERVISOR_LOG_RETENTION", "14 days")
    compression_raw = os.getenv("SUPERVISOR_LOG_COMPRESSION", "gz").strip()
    compression = None if compression_raw.lower() in {"", "none", "off", "false"} else compression_raw
    backtrace = _env_flag("SUPERVISOR_LOG_BACKTRACE", False)
    diagnose = _env_flag("SUPERVISOR_LOG_DIAGNOSE", False)

    logger.remove()
    logger.configure(extra={"name": "-", "trace_id": "-"}, patcher=_redact_record)
    logger.add(
        sys.stdout,
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
            "<level>{level:<8}</level> | trace=<cyan>{extra[trace_id]}</cyan> | "
            "<cyan>{extra[name]}</cyan> | "
            "<cyan>{file}:{line}</cyan> | {message}"
        ),
        colorize=True,
        level=level,
        backtrace=backtrace,
        diagnose=diagnose,
    )
    logger.add(
        log_dir / "supervisor.log",
        format=DEFAULT_LOG_FORMAT,
        level=level,
        rotation=rotation,
        retention=retention,
        compression=compression,
        enqueue=True,
        backtrace=backtrace,
        diagnose=diagnose,
    )
    logger.add(
        log_dir / "supervisor.warn-error.log",
        format=DEFAULT_LOG_FORMAT,
        level="WARNING",
        rotation=rotation,
        retention=retention,
        compression=compression,
        enqueue=True,
        backtrace=backtrace,
        diagnose=diagnose,
    )

    logging.basicConfig(handlers=[_InterceptHandler()], level=0, force=True)
    for noisy_logger in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastapi"):
        logging.getLogger(noisy_logger).handlers = [_InterceptHandler()]
        logging.getLogger(noisy_logger).propagate = False

    logger.bind(name=__name__).info(
        "event=logging.configured log_dir={} level={} warn_error_file={}",
        log_dir,
        level,
        log_dir / "supervisor.warn-error.log",
    )
    return log_dir
