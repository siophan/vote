import mimetypes
import re
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import ADMIN_DIR, ASSETS_DIR, STATIC_DIR, UPLOADS_DIR, get_settings
from app.errors import install_error_handlers
from app.pay import check_live_client
from app.routers import service_catalog, sms, work_desk, yangge
from app.routers import member_center, programme, content
from app.routers import admin, admin_accounts, admin_flowers, admin_shop, auth, events, me, opc, pay, seasons, shop, submissions

API_PREFIX = "/api/v1"


class PublicStaticFiles(StaticFiles):
    def lookup_path(self, path):
        # In the shared submissions folder only operator assets are static.
        # Member uploads (including pre-existing files) require a work visibility check.
        full, stat = super().lookup_path(path)
        if stat and Path(full).parent.resolve() == (UPLOADS_DIR / "submissions").resolve():
            if not re.fullmatch(r"[0-9a-f]{64}\.webp", Path(full).name):
                return "", None
        return full, stat


@asynccontextmanager
async def lifespan(_: FastAPI):
    check_live_client()  # a broken WeChat Pay config stops startup, not every pay request
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="龄花里 API", version="0.1.0", lifespan=lifespan)

    origins = settings.cors_origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials="*" not in origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_error_handlers(app)

    for r in (work_desk.router, auth.router, me.router, opc.router, sms.router, seasons.router, events.router, submissions.router, shop.router, service_catalog.router, pay.router, admin.router,
                programme.router, content.router, member_center.router, admin_flowers.router, admin_shop.router,
              admin_accounts.auth_router, admin_accounts.router):
        app.include_router(r, prefix=API_PREFIX)

    app.include_router(yangge.router, prefix=API_PREFIX)

    # Some Windows hosts have no WebP type registered for static responses.
    mimetypes.add_type("image/webp", ".webp")
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    # follow_symlink: on the server static/uploads links to a directory outside the release tree
    app.mount("/static", PublicStaticFiles(directory=STATIC_DIR, follow_symlink=True), name="static")
    # Operator console (static SPA; talks to /api/v1/admin with an admin account's bearer token).
    app.mount("/admin", StaticFiles(directory=ADMIN_DIR, html=True), name="admin")
    return app


app = create_app()
