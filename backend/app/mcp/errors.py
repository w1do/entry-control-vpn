from __future__ import annotations

from typing import Any

from pydantic import ValidationError

_FIELD_MESSAGES = {
    "missing": "Обязательное поле",
    "extra_forbidden": "Неизвестное поле",
    "int_parsing": "Ожидается целое число",
    "int_type": "Ожидается целое число",
    "int_from_float": "Ожидается целое число",
    "string_type": "Ожидается строка",
    "string_too_short": "Слишком короткое значение",
    "string_too_long": "Слишком длинное значение",
    "bool_parsing": "Ожидается логическое значение",
    "bool_type": "Ожидается логическое значение",
    "literal_error": "Недопустимое значение",
    "greater_than": "Значение меньше допустимого",
    "greater_than_equal": "Значение меньше допустимого",
    "less_than": "Значение больше допустимого",
    "less_than_equal": "Значение больше допустимого",
    "list_type": "Ожидается список",
    "dict_type": "Ожидается объект",
}


def error_payload(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"code": code, "message": message, "details": details or {}}


def validation_error_payload(exc: ValidationError) -> dict[str, Any]:
    fields = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", []))
        error_type = str(error.get("type", ""))
        message = _FIELD_MESSAGES.get(error_type, str(error.get("msg", "Некорректное значение")))
        fields.append({"field": location, "message": message})
    return error_payload(
        "validation_failed",
        "Некорректные аргументы инструмента",
        {"fields": fields},
    )
