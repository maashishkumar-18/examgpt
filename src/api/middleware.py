"""
API Middleware
Request ID injection, timing, error translation, session validation.
"""

import uuid
import time
import logging
import json
from typing import Callable, Dict, Any
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

logger = logging.getLogger(__name__)


class StructuredLoggingMiddleware(BaseHTTPMiddleware):
    """
    Add structured logging with request context.
    
    Injects request_id, method, path, and latency into all log entries.
    """
    
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = getattr(request.state, 'request_id', 'unknown')
        start = time.time()
        
        # Add request context to logging
        log_context = {
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "client_ip": request.client.host if request.client else None,
        }
        
        # If using structlog, bind context here
        # structlog.contextvars.bind_contextvars(**log_context)
        
        try:
            response = await call_next(request)
            elapsed_ms = (time.time() - start) * 1000
            
            # Log request completion
            log_entry = {
                **log_context,
                "status_code": response.status_code,
                "duration_ms": elapsed_ms,
                "level": "INFO"
            }
            
            if elapsed_ms > 5000:
                log_entry["level"] = "WARNING"
                logger.warning(json.dumps(log_entry))
            else:
                logger.info(json.dumps(log_entry))
            
            return response
            
        except Exception as e:
            elapsed_ms = (time.time() - start) * 1000
            
            # Log error with stack trace
            logger.error(
                json.dumps({
                    **log_context,
                    "error": str(e),
                    "duration_ms": elapsed_ms,
                    "level": "ERROR"
                }),
                exc_info=True
            )
            raise


class RequestIDMiddleware(BaseHTTPMiddleware):
    """
    Inject X-Request-ID into every request/response.
    
    Uses existing header if present, generates UUID if not.
    Adds to response headers and log context.
    """
    
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
        request.state.request_id = request_id
        
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


class TimingMiddleware(BaseHTTPMiddleware):
    """
    Record request processing time.
    
    Adds X-Response-Time header and tracks timing in request state.
    """
    
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        start = time.time()
        response = await call_next(request)
        elapsed_ms = (time.time() - start) * 1000
        
        response.headers["X-Response-Time"] = f"{elapsed_ms:.0f}ms"
        request.state.response_time_ms = elapsed_ms
        
        return response


class ErrorHandlingMiddleware(BaseHTTPMiddleware):
    """
    Global error handling with consistent error responses.
    
    Translates all exceptions to JSON responses with request IDs.
    """
    
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        try:
            return await call_next(request)
        except Exception as exc:
            return await self.handle_error(request, exc)
    
    async def handle_error(self, request: Request, exc: Exception) -> JSONResponse:
        """Handle any exception and return a formatted JSON response."""
        from src.application.exceptions import (
            ApplicationError,
            ProfileNotFoundError,
            ProfileValidationError,
            SessionNotFoundError,
            SessionExpiredError,
            SessionAlreadyActiveError,
            PlanGenerationError,
            RevisionGenerationError,
            PersistenceError,
        )
        
        error_mapping = {
            ProfileNotFoundError: (404, "profile_not_found"),
            SessionNotFoundError: (404, "session_not_found"),
            SessionExpiredError: (410, "session_expired"),
            SessionAlreadyActiveError: (409, "session_already_active"),
            ProfileValidationError: (400, "validation_error"),
            PlanGenerationError: (400, "plan_generation_error"),
            RevisionGenerationError: (400, "revision_generation_error"),
            PersistenceError: (500, "persistence_error"),
            ApplicationError: (400, "application_error"),
        }
        
        request_id = getattr(request.state, 'request_id', 'unknown')
        
        # Find matching error type
        status, code = 500, "internal_error"
        for exc_type, (s, c) in error_mapping.items():
            if isinstance(exc, exc_type):
                status, code = s, c
                break
        
        if status == 500:
            logger.error(f"Unhandled error [{request_id}]: {exc}", exc_info=True)
        
        return JSONResponse(
            status_code=status,
            content={
                "success": False,
                "error": {
                    "code": code,
                    "message": str(exc),
                    "request_id": request_id,
                }
            }
        )


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle Pydantic validation errors with field-level details."""
    from fastapi.exceptions import RequestValidationError
    
    request_id = getattr(request.state, 'request_id', 'unknown')
    
    if isinstance(exc, RequestValidationError):
        errors = []
        for error in exc.errors():
            field_path = ".".join(str(loc) for loc in error["loc"])
            errors.append({
                "field": field_path,
                "message": error["msg"],
                "type": error["type"],
            })
        
        return JSONResponse(
            status_code=422,
            content={
                "success": False,
                "error": {
                    "code": "validation_error",
                    "message": "Request validation failed",
                    "request_id": request_id,
                    "details": {"errors": errors},
                }
            }
        )
    
    # Fallback for other exceptions
    return JSONResponse(
        status_code=500,
        content={
            "success": False,
            "error": {
                "code": "internal_error",
                "message": str(exc),
                "request_id": request_id,
            }
        }
    )