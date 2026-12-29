from __future__ import annotations

import re
from typing import Any

MASK = "***"

_SENSITIVE_EXACT = {
    "password",
    "passwd",
    "pass",
    "passphrase",
    "secret",
    "token",
    "authorization",
    "cookie",
    "credentials",
    "private_key",
    "api_key",
    "api_token",
    "api_token_enc",
    "api_token_last4",
    "agent_token",
    "agent_token_hash",
    "connector_token",
    "connector_token_enc",
    "token_enc",
    "secret_enc",
    "reality_private_key",
    "reality_private_key_enc",
    "interconnect_uuid_enc",
    "password_hash",
    "key_hash",
    "encryption_key",
    "secret_key",
    "mcp_key",
}

_SENSITIVE_PARTS = (
    "password",
    "private_key",
    "secret_enc",
    "api_key",
    "agent_token",
    "connector_token",
    "authorization",
    "cookie",
    "mcp_key",
)

_TOKEN_KEYS = {
    "sub_token",
    "idempotency_key",
    "confirm",
}

_CAMEL_BOUNDARY_AFTER_LOWER = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_CAMEL_BOUNDARY_BEFORE_ACRONYM_END = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")
_MCP_KEY_RE = re.compile(r"mcp_\d+_[A-Za-z0-9_-]+")
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)


def _normalize_key(name: str) -> str:
    value = name.strip().replace("-", "_")
    value = _CAMEL_BOUNDARY_AFTER_LOWER.sub("_", value)
    value = _CAMEL_BOUNDARY_BEFORE_ACRONYM_END.sub("_", value)
    return value.lower()


def _is_sensitive_key(name: str) -> bool:
    normalized = _normalize_key(name)
    if normalized in _TOKEN_KEYS:
        return False
    if normalized in _SENSITIVE_EXACT:
        return True
    if any(part in normalized for part in _SENSITIVE_PARTS):
        return True
    return normalized.endswith(
        ("_secret", "_password", "_private_key", "_pass", "_passphrase", "_token")
    )


def _mask_string(value: str) -> str:
    if "PRIVATE KEY-----" in value:
        return MASK
    masked = _PRIVATE_KEY_RE.sub(MASK, value)
    masked = _MCP_KEY_RE.sub("mcp_***", masked)
    return masked


def mask_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: (MASK if _is_sensitive_key(str(key)) else mask_secrets(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [mask_secrets(item) for item in value]
    if isinstance(value, str):
        return _mask_string(value)
    return value
