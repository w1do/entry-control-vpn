from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth, require_csrf
from app.api.errors import ApiError
from app.core.db import get_session
from app.services.backup import BackupError, export_backup, restore_backup

router = APIRouter(prefix="/api/v1/backup", tags=["backup"])


def _passphrase(request: Request) -> str:
    value = request.app.state.settings.backup_passphrase
    if not value:
        raise ApiError(
            "backup_not_configured",
            "Задайте BACKUP_PASSPHRASE в окружении панели, чтобы использовать backup",
            409,
        )
    return value


@router.get("/info")
async def backup_info(
    request: Request,
    auth: AuthContext = Depends(get_auth),
) -> dict:
    value = request.app.state.settings.backup_passphrase
    return {"configured": bool(value), "min_length": 8}


@router.get("/export")
async def backup_export(
    request: Request,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> Response:
    settings = request.app.state.settings
    payload = await export_backup(
        db,
        request.app.state.secret_box,
        _passphrase(request),
        app_version=settings.version,
    )
    body = json.dumps(payload, ensure_ascii=False, indent=2).encode()
    filename = "vpn-panel-backup-" + payload["created_at"][:19].replace(":", "-") + ".json"
    return Response(
        content=body,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/import")
async def backup_import(
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    settings = request.app.state.settings
    try:
        return await restore_backup(
            db,
            request.app.state.secret_box,
            _passphrase(request),
            payload,
            app_version=settings.version,
        )
    except BackupError as exc:
        raise ApiError("invalid_backup", str(exc), 400) from exc
