from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Route

from app.api import agent as agent_api
from app.api import auth as auth_api
from app.api import backup as backup_api
from app.api import clients as clients_api
from app.api import cloudflare_tunnels as cloudflare_tunnels_api
from app.api import events as events_api
from app.api import exits as exits_api
from app.api import groups as groups_api
from app.api import health, stubs
from app.api import incidents as incidents_api
from app.api import jobs as jobs_api
from app.api import mcp_keys as mcp_keys_api
from app.api import metrics as metrics_api
from app.api import routing as routing_api
from app.api import servers as servers_api
from app.api import sites as sites_api
from app.api import subscription as subscription_api
from app.api import tunnels as tunnels_api
from app.api.errors import ApiError
from app.core.config import Settings, get_settings
from app.core.crypto import SecretBox
from app.core.db import create_all, dispose_engine, get_session_factory, init_engine
from app.core.logging import configure_logging, get_logger
from app.mcp.auth import McpEndpoint
from app.mcp.registry import McpToolRegistry
from app.mcp.server import build_mcp_server
from app.mcp.tools import build_default_registry
from app.services.auth import bootstrap_admin
from app.services.rate_limit import LoginRateLimiter, SlidingWindowRateLimiter
from app.services.runner import JobRunner
from app.services.scheduler_setup import setup_scheduler

log = get_logger("app.main")


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    init_engine(settings)
    if settings.auto_create_schema:
        await create_all()
    async with get_session_factory()() as db:
        created = await bootstrap_admin(db, settings)
        if created is not None:
            log.info(
                "admin_bootstrapped",
                extra={"data": {"email": created.email, "weak_password": created.must_change_password}},
            )
    async with AsyncExitStack() as stack:
        mcp_session_manager = getattr(app.state, "mcp_session_manager", None)
        if mcp_session_manager is not None:
            await stack.enter_async_context(mcp_session_manager.run())
        app.state.job_runner = JobRunner(settings, app.state.secret_box, get_session_factory())
        scheduler: AsyncIOScheduler | None = None
        if settings.scheduler_enabled:
            try:
                scheduler = setup_scheduler(app, settings)
            except Exception:  # noqa: BLE001
                log.exception("scheduler_start_failed")

        tunnel_manager = None
        if settings.panel_tunnels_enabled:
            from app.services.tunnels import TunnelManager

            tunnel_manager = TunnelManager(settings, app.state.secret_box, get_session_factory())
            app.state.tunnel_manager = tunnel_manager
            await tunnel_manager.start()

        try:
            yield
        finally:
            if tunnel_manager is not None:
                await tunnel_manager.stop()
            if scheduler is not None:
                scheduler.shutdown(wait=False)
            await app.state.job_runner.shutdown()
            await dispose_engine()


def create_app(
    settings: Settings | None = None,
    *,
    mcp_registry: McpToolRegistry | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(
        title=settings.app_name,
        version=settings.version,
        lifespan=_lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.secret_box = SecretBox(settings.encryption_key)
    app.state.login_limiter = LoginRateLimiter(
        max_attempts=settings.login_rate_limit_attempts,
        window_seconds=settings.login_rate_limit_window_seconds,
        block_seconds=settings.login_block_seconds,
    )
    app.state.mcp_limiter = SlidingWindowRateLimiter(
        max_requests=settings.mcp_rate_limit_requests,
        window_seconds=settings.mcp_rate_limit_window_seconds,
    )
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "X-CSRF-Token",
                "Mcp-Session-Id",
                "MCP-Protocol-Version",
                "Last-Event-ID",
            ],
            expose_headers=["Mcp-Session-Id", "X-Request-ID"],
        )

    @app.middleware("http")
    async def observability(request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = uuid.uuid4().hex[:16]
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("request_failed", extra={"request_id": request_id})
            raise
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
        )
        if settings.session_cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.url.path != "/healthz":
            log.info(
                "request",
                extra={
                    "request_id": request_id,
                    "duration_ms": duration_ms,
                    "data": {
                        "method": request.method,
                        "path": request.url.path,
                        "status": response.status_code,
                    },
                },
            )
        return response

    @app.exception_handler(ApiError)
    async def _api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
        payload: dict = {"error": {"code": exc.code, "message": exc.message}}
        if exc.details:
            payload["error"]["details"] = exc.details
        return JSONResponse(payload, status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [
            {"loc": ".".join(str(part) for part in error.get("loc", [])), "msg": error.get("msg", "")}
            for error in exc.errors()
        ]
        return JSONResponse(
            {
                "error": {
                    "code": "validation_error",
                    "message": "Некорректный запрос",
                    "details": {"fields": fields},
                }
            },
            status_code=422,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed"}.get(
            exc.status_code, "http_error"
        )
        return JSONResponse(
            {"error": {"code": code, "message": str(exc.detail)}},
            status_code=exc.status_code,
            headers=getattr(exc, "headers", None) or None,
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled_error")
        return JSONResponse(
            {"error": {"code": "internal_error", "message": "Внутренняя ошибка сервера"}},
            status_code=500,
        )

    app.include_router(health.router)
    app.include_router(auth_api.router)
    app.include_router(servers_api.router)
    app.include_router(exits_api.router)
    app.include_router(groups_api.router)
    app.include_router(sites_api.router)
    app.include_router(routing_api.router)
    app.include_router(clients_api.router)
    app.include_router(backup_api.router)
    app.include_router(tunnels_api.router)
    app.include_router(cloudflare_tunnels_api.router)
    app.include_router(events_api.router)
    app.include_router(incidents_api.router)
    app.include_router(metrics_api.router)
    app.include_router(jobs_api.router)
    app.include_router(mcp_keys_api.router)
    app.include_router(agent_api.router)
    app.include_router(subscription_api.router)
    app.include_router(metrics_api.prometheus_router)
    app.include_router(stubs.router)

    registry = mcp_registry or build_default_registry()
    app.state.mcp_registry = registry
    mcp_server = build_mcp_server(
        registry,
        settings,
        secret_box=app.state.secret_box,
        app_state=app.state,
    )
    mcp_session_manager = StreamableHTTPSessionManager(
        app=mcp_server,
        stateless=settings.mcp_stateless,
    )
    app.state.mcp_session_manager = mcp_session_manager
    mcp_endpoint = McpEndpoint(mcp_session_manager, app.state.mcp_limiter)
    app.router.routes.append(Route("/mcp", endpoint=mcp_endpoint, include_in_schema=False))
    app.router.routes.append(Route("/mcp/", endpoint=mcp_endpoint, include_in_schema=False))

    static_dir = Path(settings.static_dir) if settings.static_dir else Path(__file__).parent / "static"
    index_file = static_dir / "index.html"
    if index_file.is_file():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str) -> FileResponse:
            if full_path:
                candidate = (static_dir / full_path).resolve()
                try:
                    candidate.relative_to(static_dir.resolve())
                except ValueError:
                    return FileResponse(
                        index_file, headers={"Cache-Control": "no-store, must-revalidate"}
                    )
                if candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(
                index_file, headers={"Cache-Control": "no-store, must-revalidate"}
            )

    return app


app = create_app()
