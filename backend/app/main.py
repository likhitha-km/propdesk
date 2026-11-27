"""PropDesk API - modular monolith (FastAPI)."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import get_settings
from app.core import cache
from app.db.registry import dispose_registry
from app.db.tenant import dispose_tenants
from app.jobs import scheduler
from app.modules import (admin, allocation, auth, crm, dashboard, migration, notifications, platform, reports, sla)
from app.modules.ai import inference
from app.modules.tickets import router as tickets

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("propdesk")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    if s.env == "production" and not s.cookie_secure:
        log.warning("PROPDESK_COOKIE_SECURE should be true in production.")
    # Load the analysis models in the background so the first ticket does not wait.
    asyncio.get_running_loop().run_in_executor(None, inference.models_status)
    scheduler.start()
    yield
    scheduler.stop()
    await dispose_tenants()
    await dispose_registry()
    await cache.close()


app = FastAPI(title="PropDesk API", version="1.0.0", lifespan=lifespan,
              docs_url="/api/docs" if get_settings().env != "production" else None, redoc_url=None, openapi_url="/api/openapi.json")
app.add_middleware(CORSMiddleware, allow_origins=get_settings().allowed_origins, allow_credentials=True,
                   allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"], allow_headers=["Content-Type", "X-CSRF-Token", "Idempotency-Key"])


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Cache-Control", "no-store")
    if get_settings().cookie_secure:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "ERROR", "message": str(exc.detail) if exc.status_code < 500 else "Something went wrong."}
    if exc.status_code == 404 and not isinstance(exc.detail, dict):
        detail = {"code": "NOT_FOUND", "message": "Not found."}
    if exc.status_code == 405:
        detail = {"code": "NOT_ALLOWED", "message": "This action is not available."}
    return JSONResponse(status_code=exc.status_code, content={"error": detail})


FIELD_LABELS = {"subject": "Issue summary", "description": "Call notes", "property_id": "Property", "caller_name": "Caller name",
                "email": "Email", "full_name": "Name", "body": "Message", "new_password": "New password", "code": "Code", "name": "Name"}


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    loc = [str(x) for x in first.get("loc", []) if x not in ("body", "query", "path")]
    field = FIELD_LABELS.get(loc[-1], loc[-1].replace("_", " ").capitalize()) if loc else "A field"
    kind = first.get("type", "")
    ctx = first.get("ctx") or {}
    if kind == "string_too_short":
        msg = f"{field} is too short (at least {ctx.get('min_length')} characters)."
    elif kind == "string_too_long":
        msg = f"{field} is too long (at most {ctx.get('max_length')} characters)."
    elif kind == "missing":
        msg = f"{field} is required."
    elif kind in ("value_error",) and "email" in str(first.get("msg", "")).lower():
        msg = "Enter a valid email address."
    else:
        msg = f"{field} is not valid."
    return JSONResponse(status_code=422, content={"error": {"code": "INVALID", "message": msg, "field": loc[-1] if loc else None}})


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"error": {"code": "SERVER_ERROR", "message": "Something went wrong. Please try again."}})


API = "/api/v1"
for r in (auth.router, tickets.router, crm.router, allocation.router, sla.router, notifications.router, dashboard.router, reports.router,
          migration.router, admin.router, platform.router):
    app.include_router(r, prefix=API)


@app.get("/api/health")
async def health():
    return {"status": "ok", "analysis": inference.models_status()}
