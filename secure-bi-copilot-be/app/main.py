import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from openai import APIError as OpenAIAPIError
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from .auth import (
    AccountExistsError,
    AuthenticationError,
    actor_from_bearer,
    initialize_auth,
    invite_user,
    login,
    register_company,
    tenant_users,
)
from .config import get_settings
from .db import engine
from .secure_demo import (
    Actor,
    LLMRateLimitExceeded,
    RateLimitExceeded,
    assess_prompt,
    audit,
    check_api_rate_limit,
    check_auth_rate_limit,
    dashboard,
    managed_data_source,
)

logger = logging.getLogger(__name__)
settings = get_settings()

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
RoleName = Literal["sales_manager", "operations_manager", "hr_manager", "security_admin", "tenant_admin"]


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    initialize_auth()
    yield


app = FastAPI(title=settings.app_name, version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Retry-After"],
)


def _error(status_code: int, detail: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": detail}, headers=headers)


@app.exception_handler(AuthenticationError)
async def authentication_error(_: Request, exc: AuthenticationError) -> JSONResponse:
    return _error(401, str(exc), {"WWW-Authenticate": "Bearer"})


@app.exception_handler(PermissionError)
async def permission_error(_: Request, exc: PermissionError) -> JSONResponse:
    return _error(403, str(exc))


@app.exception_handler(AccountExistsError)
async def account_exists(_: Request, exc: AccountExistsError) -> JSONResponse:
    return _error(409, str(exc))


@app.exception_handler(RateLimitExceeded)
async def rate_limited(_: Request, exc: RateLimitExceeded) -> JSONResponse:
    return _error(429, str(exc), {"Retry-After": str(exc.retry_after)})


@app.exception_handler(LLMRateLimitExceeded)
async def llm_rate_limited(_: Request, exc: LLMRateLimitExceeded) -> JSONResponse:
    return _error(429, "LLM call rate limit exceeded", {"Retry-After": str(exc.retry_after)})


@app.exception_handler(OpenAIAPIError)
async def llm_provider_error(_: Request, exc: OpenAIAPIError) -> JSONResponse:
    logger.warning("Language model provider error: %s", type(exc).__name__)
    return _error(502, "The language model provider returned an error. Please try again.")


@app.exception_handler(SQLAlchemyError)
async def database_error(_: Request, exc: SQLAlchemyError) -> JSONResponse:
    logger.exception("Database error", exc_info=exc)
    return _error(503, "The managed operating database is unavailable")


@app.exception_handler(RuntimeError)
async def service_unavailable(_: Request, exc: RuntimeError) -> JSONResponse:
    return _error(503, str(exc))


def current_actor(authorization: Annotated[str | None, Header()] = None) -> Actor:
    return actor_from_bearer(authorization)


CurrentActor = Annotated[Actor, Depends(current_actor)]


def _auth_rate_limit(request: Request) -> None:
    client = request.client.host if request.client else "unknown"
    allowed, retry_after = check_auth_rate_limit(client)
    if not allowed:
        raise RateLimitExceeded(retry_after, "Too many sign-in attempts. Please wait and try again.")


class SecureQueryRequest(BaseModel):
    prompt: str = Field(min_length=3, max_length=1500)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255, pattern=EMAIL_PATTERN)
    password: str = Field(min_length=8, max_length=200)


class RegisterRequest(LoginRequest):
    company_name: str = Field(min_length=2, max_length=120)
    display_name: str = Field(min_length=2, max_length=120)


class InviteRequest(LoginRequest):
    display_name: str = Field(min_length=2, max_length=120)
    role: RoleName


class MetaResponse(BaseModel):
    app_name: str
    model: str
    copilot_mode: Literal["openai"]
    llm_configured: bool
    self_registration_enabled: bool


def actor_payload(actor: Actor) -> dict:
    return {"email": actor.email, "role": actor.role, "tenant_id": actor.tenant_id}


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/health/ready")
def ready() -> dict:
    try:
        with engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ready"}


@app.post("/api/auth/login", dependencies=[Depends(_auth_rate_limit)])
def auth_login(request: LoginRequest) -> dict:
    token, actor = login(request.email, request.password)
    return {"access_token": token, "user": actor_payload(actor)}


@app.post("/api/auth/register", dependencies=[Depends(_auth_rate_limit)])
def auth_register(request: RegisterRequest) -> dict:
    token, actor = register_company(request.company_name, request.email, request.display_name, request.password)
    return {"access_token": token, "user": actor_payload(actor)}


@app.get("/api/auth/me")
def auth_me(actor: CurrentActor) -> dict:
    return actor_payload(actor)


@app.get("/api/admin/users")
def admin_users(actor: CurrentActor) -> list[dict]:
    return tenant_users(actor)


@app.post("/api/admin/users")
def admin_invite(request: InviteRequest, actor: CurrentActor) -> dict:
    try:
        invite_user(actor, request.email, request.display_name, request.role, request.password)
    except AccountExistsError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "invited"}


@app.get("/api/admin/data-source")
def admin_data_source(actor: CurrentActor) -> dict:
    return managed_data_source(actor)


@app.post("/api/secure/query")
def secure_query(request: SecureQueryRequest, actor: CurrentActor) -> dict:
    allowed, retry_after = check_api_rate_limit(actor)
    if not allowed:
        raise RateLimitExceeded(retry_after, "API rate limit exceeded")
    safe, reason = assess_prompt(request.prompt)
    if not safe:
        audit(actor, "prompt_injection_detected", "blocked")
        raise HTTPException(status_code=422, detail=reason)
    return dashboard(actor, request.prompt)


@app.get("/api/meta", response_model=MetaResponse)
def meta() -> MetaResponse:
    return MetaResponse(
        app_name=settings.app_name,
        model=settings.openai_model,
        copilot_mode="openai",
        llm_configured=bool(settings.openai_api_key),
        self_registration_enabled=settings.self_registration_enabled,
    )
