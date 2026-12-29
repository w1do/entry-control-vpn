from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth, require_csrf
from app.core.db import get_session
from app.services.backup import backup_config, export_payload, import_payload

router = APIRouter(prefix="/api/v1/backup", tags=["backup"])


@router.get("/info")
async def backup_info(
    request: Request,
    auth: AuthContext = Depends(get_auth),
) -> dict:
    return backup_config(request.app.state.settings)


@router.get("/export")
async def backup_export(
    request: Request,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> Response:
    settings = request.app.state.settings
    payload = await export_payload(db, request.app.state.secret_box, settings)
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
    return await import_payload(db, request.app.state.secret_box, settings, payload)
