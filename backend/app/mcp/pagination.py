from __future__ import annotations

import base64
import json
from typing import Any

from app.api.errors import ApiError

MAX_PAGE_LIMIT = 200
DEFAULT_PAGE_LIMIT = 50


def encode_cursor(value: dict[str, Any]) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> dict[str, Any]:
    try:
        padding = "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(cursor + padding)
        parsed = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ApiError(
            "validation_failed",
            "Некорректный курсор",
            400,
            details={"fields": [{"field": "cursor", "message": "Некорректный курсор"}]},
        ) from exc
    if not isinstance(parsed, dict):
        raise ApiError(
            "validation_failed",
            "Некорректный курсор",
            400,
            details={"fields": [{"field": "cursor", "message": "Некорректный курсор"}]},
        )
    return parsed


def paginate_sequence(
    items: list[dict[str, Any]],
    *,
    limit: int = DEFAULT_PAGE_LIMIT,
    cursor: str | None = None,
    id_field: str = "id",
) -> dict[str, Any]:
    sorted_items = sorted(items, key=lambda item: item.get(id_field, 0))
    after = None
    if cursor:
        parsed = decode_cursor(cursor)
        after = parsed.get("after")
        if not isinstance(after, int):
            raise ApiError(
                "validation_failed",
                "Некорректный курсор",
                400,
                details={"fields": [{"field": "cursor", "message": "Некорректный курсор"}]},
            )
    if after is not None:
        sorted_items = [item for item in sorted_items if item.get(id_field, 0) > after]
    page = sorted_items[:limit]
    has_more = len(sorted_items) > limit
    result: dict[str, Any] = {"items": page}
    if has_more and page:
        result["next_cursor"] = encode_cursor({"after": page[-1][id_field]})
    return result
