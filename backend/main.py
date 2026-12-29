import os

from fastapi import FastAPI, APIRouter, Depends
from fastapi.responses import JSONResponse

from backend.auth.dependencies import get_current_active_user
from backend.auth.models import CurrentUser
from backend.auth.router import auth_router
from backend.auth.exceptions import (
    InvalidTokenError,
    ExpiredTokenError,
    InactiveUserError,
    InsufficientPermissionError
)

from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(
    title="Sentinel AI API Gateway",
    description="Sentinel AI — Data Platform Backend Services",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    # Logins use a header, not cookies, so credentials stay off
    allow_origins=[origin.strip() for origin in os.getenv("CORS_ORIGINS", "*").split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Global Exception Handlers for Auth Exception mapping
@app.exception_handler(InvalidTokenError)
@app.exception_handler(ExpiredTokenError)
def invalid_token_handler(request, exc):
    return JSONResponse(status_code=401, content={"detail": str(exc)})


@app.exception_handler(InactiveUserError)
def inactive_user_handler(request, exc):
    return JSONResponse(status_code=403, content={"detail": str(exc)})


@app.exception_handler(InsufficientPermissionError)
def insufficient_permission_handler(request, exc):
    return JSONResponse(status_code=403, content={"detail": str(exc)})


from backend.core.router import core_router
from backend.analytics.router import analytics_router
from backend.ai.router import ai_router, translate_text, TranslateRequest
from backend.crime_pattern.routes.router import crime_pattern_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth_router)
api_router.include_router(core_router)
api_router.include_router(analytics_router)
api_router.include_router(ai_router)

app.include_router(api_router)
app.include_router(crime_pattern_router)


@app.post("/api/translate", tags=["ai"])
def translate(request: TranslateRequest, current_user: CurrentUser = Depends(get_current_active_user)):
    """Older address of /api/v1/ai/translate."""
    return translate_text(request, current_user)


@app.get("/")
def read_root():
    return {"status": "healthy", "service": "Sentinel AI API Gateway"}
