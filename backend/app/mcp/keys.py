from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from datetime import datetime

from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.db import dispose_engine, get_session_factory, init_engine
from app.core.security import new_token, sha256_hex
from app.core.timeutils import utcnow
from app.models.mcp import McpKey

_SCOPE_RE = re.compile(r"^(?:[a-z][a-z0-9_]*|\*):(?:read|write|danger|\*)$")


def parse_scopes(raw: str | None) -> list[str]:
    value = (raw or "").strip() or "*:read"
    scopes: list[str] = []
    for part in value.split(","):
        scope = part.strip().lower()
        if not scope:
            continue
        if not _SCOPE_RE.match(scope):
            raise ValueError(f"Некорректный scope: {part.strip()}")
        if scope not in scopes:
            scopes.append(scope)
    if not scopes:
        raise ValueError("Укажите хотя бы один scope")
    return scopes


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


async def create_key(name: str, scopes: list[str]) -> str:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Имя ключа не может быть пустым")
    clean_scopes = parse_scopes(",".join(scopes))
    async with get_session_factory()() as db:
        key = McpKey(
            name=clean_name,
            key_hash=sha256_hex(new_token(16)),
            scopes=clean_scopes,
        )
        db.add(key)
        await db.flush()
        token = f"mcp_{key.id}_{new_token(32)}"
        key.key_hash = sha256_hex(token)
        await db.commit()
        return token


async def list_keys() -> list[dict]:
    async with get_session_factory()() as db:
        rows = list((await db.scalars(select(McpKey).order_by(McpKey.id))).all())
    return [
        {
            "id": row.id,
            "name": row.name,
            "scopes": row.scopes,
            "created_at": _iso(row.created_at),
            "last_used_at": _iso(row.last_used_at),
            "revoked_at": _iso(row.revoked_at),
            "active": row.revoked_at is None,
        }
        for row in rows
    ]


async def revoke_key(key_id: int) -> bool:
    async with get_session_factory()() as db:
        key = await db.get(McpKey, key_id)
        if key is None:
            return False
        if key.revoked_at is None:
            key.revoked_at = utcnow()
            await db.commit()
        return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.mcp.keys")
    subparsers = parser.add_subparsers(dest="command", required=True)
    create_parser = subparsers.add_parser("create")
    create_parser.add_argument("--name", required=True)
    create_parser.add_argument("--scopes", default="*:read")
    subparsers.add_parser("list")
    revoke_parser = subparsers.add_parser("revoke")
    revoke_parser.add_argument("--id", dest="key_id", type=int, required=True)
    return parser


async def _run(args: argparse.Namespace, settings: Settings) -> int:
    init_engine(settings)
    try:
        if args.command == "create":
            try:
                scopes = parse_scopes(args.scopes)
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            try:
                token = await create_key(args.name, scopes)
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            print(token)
            return 0
        if args.command == "list":
            for row in await list_keys():
                print(json.dumps(row, ensure_ascii=False))
            return 0
        if args.command == "revoke":
            if not await revoke_key(args.key_id):
                print("Ключ не найден", file=sys.stderr)
                return 1
            print(json.dumps({"id": args.key_id, "revoked": True}, ensure_ascii=False))
            return 0
    finally:
        await dispose_engine()
    return 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return asyncio.run(_run(args, get_settings()))


if __name__ == "__main__":
    raise SystemExit(main())
