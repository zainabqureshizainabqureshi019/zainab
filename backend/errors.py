"""Consistent API error responses."""

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
import psycopg2


def error_payload(code: str, message: str, details=None):
    payload = {
        "error": {
            "code": code,
            "message": message,
        }
    }
    if details is not None:
        payload["error"]["details"] = details
    return payload


async def http_exception_handler(request: Request, exc: HTTPException):
    code = "HTTP_ERROR"
    if exc.status_code == 400:
        code = "BAD_REQUEST"
    elif exc.status_code == 401:
        code = "UNAUTHORIZED"
    elif exc.status_code == 403:
        code = "FORBIDDEN"
    elif exc.status_code == 404:
        code = "NOT_FOUND"
    elif exc.status_code == 409:
        code = "CONFLICT"
    elif exc.status_code == 422:
        code = "VALIDATION_ERROR"

    detail = str(exc.detail)
    content = error_payload(code, detail)
    content["detail"] = detail
    return JSONResponse(
        status_code=exc.status_code,
        content=content,
        headers=getattr(exc, "headers", None),
    )


async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
):
    details = [
        {
            "field": ".".join(str(item) for item in error["loc"][1:]),
            "message": error["msg"],
        }
        for error in exc.errors()
    ]
    detail = "The request contains invalid values."
    content = error_payload("VALIDATION_ERROR", detail, details)
    content["detail"] = detail
    return JSONResponse(status_code=422, content=content)


async def database_exception_handler(
    request: Request,
    exc: psycopg2.Error,
):
    detail = "The database request could not be completed."
    content = error_payload("DATABASE_ERROR", detail)
    content["detail"] = detail
    return JSONResponse(status_code=500, content=content)


async def internal_exception_handler(request: Request, exc: Exception):
    detail = "An unexpected server error occurred."
    content = error_payload("INTERNAL_ERROR", detail)
    content["detail"] = detail
    return JSONResponse(status_code=500, content=content)
