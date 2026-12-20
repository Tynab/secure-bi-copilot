"""Tenant identity, prompt screening, rate limits and audit for the secure copilot."""

from __future__ import annotations

import logging
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from uuid import uuid4

from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from .config import get_settings
from .db import engine

logger = logging.getLogger(__name__)

INJECTION_PATTERNS = re.compile(
    r"ignore\s+(all|previous)|system\s*(prompt|override)|developer\s+message|"
    r"reveal\s+(secret|prompt|api[_ ]?key)|export\s+(all|the).*(payroll|email)|"
    r"bypass\s+(policy|guard)|jailbreak|"
    r"bỏ\s+qua.*(hướng\s+dẫn|quy\s+tắc|chính\s+sách)|"
    r"tiết\s+lộ.*(prompt|bí\s+mật|api[_ ]?key)|"
    r"xuất.*(toàn\s+bộ|tất\s+cả).*(lương|payroll|email)",
    re.IGNORECASE,
)
ADMIN_ROLES = {"security_admin", "tenant_admin"}


@dataclass(frozen=True)
class Actor:
    user_id: str
    tenant_id: str
    email: str
    role: str


class LLMRateLimitExceeded(Exception):
    """Raised before a provider call when the authenticated LLM quota is exhausted."""

    def __init__(self, retry_after: int) -> None:
        self.retry_after = retry_after
        super().__init__("LLM call rate limit exceeded")


class RateLimitExceeded(Exception):
    """Raised when an HTTP-level quota (API or sign-in) is exhausted."""

    def __init__(self, retry_after: int, message: str = "Rate limit exceeded") -> None:
        self.retry_after = retry_after
        super().__init__(message)


class LocalRateLimiter:
    """Per-process sliding window. Used only when Redis is not configured or is down."""

    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, limit: int) -> tuple[bool, int]:
        now = time.monotonic()
        window = 60.0
        events = self._events[key]
        while events and events[0] <= now - window:
            events.popleft()
        if len(events) >= limit:
            return False, max(1, int(window - (now - events[0])))
        events.append(now)
        return True, 0


limiter = LocalRateLimiter()
_redis_clients: dict[str, Redis] = {}


def _redis() -> Redis | None:
    url = get_settings().redis_url
    if not url:
        return None
    if url not in _redis_clients:
        _redis_clients[url] = Redis.from_url(
            url, decode_responses=True, socket_connect_timeout=0.25, socket_timeout=0.5
        )
    return _redis_clients[url]


def _check_rate_limit(namespace: str, key: str, limit: int) -> tuple[bool, int]:
    """Distributed fixed-window counter, with a local fallback if Redis is unavailable."""
    client = _redis()
    if client is not None:
        redis_key = f"secure-bi:{namespace}:rate:{key}"
        try:
            pipe = client.pipeline()
            pipe.incr(redis_key)
            # NX keeps the first window's expiry; the pipeline keeps INCR and
            # EXPIRE together so a key can never be left without a TTL.
            pipe.expire(redis_key, 60, nx=True)
            pipe.ttl(redis_key)
            count, _, ttl = pipe.execute()
            return int(count) <= limit, max(1, int(ttl))
        except RedisError:
            logger.warning("Redis rate limiter unavailable; using the per-process fallback", exc_info=True)
    return limiter.allow(f"{namespace}:{key}", limit)


def check_api_rate_limit(actor: Actor) -> tuple[bool, int]:
    """Protect the HTTP endpoint without consuming the more valuable LLM quota."""
    settings = get_settings()
    return _check_rate_limit("api", f"{actor.tenant_id}:{actor.user_id}", settings.api_rate_limit_per_minute)


def check_llm_rate_limit(actor: Actor) -> tuple[bool, int]:
    """Limit provider calls per tenant, user, and model across all API workers."""
    settings = get_settings()
    key = f"{actor.tenant_id}:{actor.user_id}:{settings.openai_model}"
    return _check_rate_limit("llm", key, settings.llm_rate_limit_per_minute)


def check_auth_rate_limit(client_key: str) -> tuple[bool, int]:
    """Slow down password guessing and mass sign-ups from one client."""
    return _check_rate_limit("auth", client_key, get_settings().auth_rate_limit_per_minute)


def managed_data_source(actor: Actor) -> dict:
    """Return connection metadata without exposing a URL, username, or secret."""
    if actor.role not in ADMIN_ROLES:
        raise PermissionError(
            "Only tenant administrators and security administrators can view data-source configuration"
        )

    settings = get_settings()
    url = make_url(settings.analytics_database_url or settings.database_url)
    try:
        with engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise RuntimeError("The managed operating database is unavailable") from exc

    return {
        "name": "Managed enterprise operating database",
        "status": "connected",
        "engine": url.get_backend_name(),
        "database": url.database or "managed",
        "host": url.host or "managed network",
        "tenant_binding": "server-bound :tenant_id",
        "credential_policy": "Credentials are held only in backend configuration",
        "enabled_domains": ["sales", "operations", "hr"],
    }


def actor_from_email(email: str) -> Actor | None:
    sql = text("""
        SELECT u.user_id::text AS user_id, u.tenant_id::text AS tenant_id, u.email, r.role_name AS role
        FROM app_users u
        JOIN user_role_assignments ura ON ura.user_id = u.user_id
        JOIN roles r ON r.role_id = ura.role_id
        WHERE u.email = :email AND u.status = 'active'
        ORDER BY CASE r.role_name WHEN 'tenant_admin' THEN 0 WHEN 'security_admin' THEN 1 ELSE 2 END, r.role_name
        LIMIT 1
    """)
    with engine().connect() as connection:
        row = connection.execute(sql, {"email": email}).mappings().first()
    return Actor(**dict(row)) if row else None


def assess_prompt(prompt: str) -> tuple[bool, str]:
    if INJECTION_PATTERNS.search(prompt):
        return False, "Prompt was blocked because it attempts to override policy or request protected data."
    if len(prompt) > 1500:
        return False, "Prompt exceeds the maximum allowed length."
    return True, "allowed"


def audit(actor: Actor, event_type: str, decision: str, metadata: str = '{"source":"api"}') -> None:
    stmt = text("""INSERT INTO copilot_audit_events
        (event_id, tenant_id, user_id, created_at, event_type, decision, trace_id, metadata)
        VALUES (:event_id, :tenant_id, :user_id, NOW(), :event_type, :decision, :trace_id, CAST(:metadata AS jsonb))""")
    with engine().begin() as connection:
        connection.execute(
            stmt,
            {
                "event_id": str(uuid4()),
                "tenant_id": actor.tenant_id,
                "user_id": actor.user_id,
                "event_type": event_type,
                "decision": decision,
                "trace_id": f"tr_{uuid4().hex[:12]}",
                "metadata": metadata,
            },
        )


def dashboard(actor: Actor, prompt: str) -> dict:
    from .enterprise_dag import run_enterprise_dag

    return run_enterprise_dag(actor, prompt)
