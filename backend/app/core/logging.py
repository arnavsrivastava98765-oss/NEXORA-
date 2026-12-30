from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

REDACTED = "[REDACTED]"

_SENSITIVE_KEY_RE = re.compile(
    r"(api[_-]?key|token|secret|password|authorization|cookie|credential|x-api-key|x-goog-api-key)",
    re.IGNORECASE,
)

_SECRET_VALUE_PATTERNS = [
    re.compile(r"\bsk-(?:or-v1-|ant-|proj-)?[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bnvapi-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{25,}\b"),
    re.compile(r"\b(?:nfp|vcp)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bBSA[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\b(?:Bearer|Basic|Token)\s+[A-Za-z0-9._+/=-]{12,}\b", re.IGNORECASE),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)([?&](?:key|api_key|token|code|secret)=)[^&\s\"']+"),
    re.compile(r"(?i)(x-(?:api|goog-api|subscription)-(?:key|token)\s*[:=]\s*)[^\s,;\"']+"),
]


def redact_string(value: str) -> str:
    text = value
    for pat in _SECRET_VALUE_PATTERNS:
        if pat.groups >= 1:
            text = pat.sub(r"\1" + REDACTED, text)
        else:
            text = pat.sub(REDACTED, text)
    return text


def redact_value(value: Any, *, key: str = "", redact_messages: bool = True) -> Any:
    if key and _SENSITIVE_KEY_RE.search(key):
        return REDACTED
    if redact_messages and key.lower() in {"content", "prompt", "message", "messages"}:
        return "[MESSAGE_REDACTED]"
    if isinstance(value, str):
        return redact_string(value)
    if isinstance(value, dict):
        return {
            str(k): redact_value(v, key=str(k), redact_messages=redact_messages)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact_value(v, redact_messages=redact_messages) for v in value]
    return value


class RedactingJsonFormatter(logging.Formatter):
    def __init__(self, redact_messages: bool = True) -> None:
        super().__init__()
        self.redact_messages = redact_messages

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact_string(record.getMessage()),
        }
        extra = getattr(record, "extra_data", None)
        if isinstance(extra, dict):
            payload["data"] = redact_value(extra, redact_messages=self.redact_messages)
        if record.exc_info:
            payload["exc"] = redact_string(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str = "INFO", redact_messages: bool = True) -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingJsonFormatter(redact_messages=redact_messages))
    root.handlers = [handler]
    # Keep noisy HTTP client libraries from logging raw URLs with query keys
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.handlers = [handler]
    access_logger.propagate = False
