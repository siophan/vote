import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger(__name__)

_DEFAULT_DETAIL = {
    400: "请求有误",
    401: "请先登录",
    403: "没有权限",
    404: "接口不存在",
    405: "请求方法不支持",
}


def bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=detail)


def not_found(detail: str) -> HTTPException:
    return HTTPException(status_code=404, detail=detail)


def _field_name(loc: tuple) -> str:
    parts = [str(p) for p in loc if p not in ("body", "query", "path", "header")]
    return ".".join(parts)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        field = _field_name(tuple(errors[0].get("loc", ()))) if errors else ""
        detail = f"请求参数有误：{field}" if field else "请求参数有误"
        return JSONResponse(status_code=400, content={"detail": detail})

    # A value the database refuses (an id past the integer range, a NUL byte in a string, a string
    # longer than its column) comes from the request, not from a bug: answer 400, not 500. The
    # request's session is closed (rolled back) by get_db as usual.
    @app.exception_handler(DataError)
    async def _data(request: Request, exc: DataError) -> JSONResponse:
        log.warning("refused by the database: %s %s: %s", request.method, request.url.path, exc.orig)
        return JSONResponse(status_code=400, content={"detail": "请求参数有误"})

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail
        if not isinstance(detail, str) or detail in ("Not Found", "Method Not Allowed", "Unauthorized", "Forbidden", "Bad Request"):
            detail = _DEFAULT_DETAIL.get(exc.status_code, "请求失败")
        return JSONResponse(status_code=exc.status_code, content={"detail": detail}, headers=getattr(exc, "headers", None))
