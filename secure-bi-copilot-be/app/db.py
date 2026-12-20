"""Database engines and the tenant-scoped, read-only query runner."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from .config import get_settings


@lru_cache(maxsize=4)
def _engine(url: str) -> Engine:
    # One pooled engine per URL for the whole process.
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5, pool_recycle=1800)


def engine() -> Engine:
    """Owner connection used for authentication, audit and migrations."""
    return _engine(get_settings().database_url)


def analytics_engine() -> Engine:
    """Least-privilege connection used for model-generated SQL."""
    settings = get_settings()
    return _engine(settings.analytics_database_url or settings.database_url)


def _json_value(value: Any) -> Any:
    return float(value) if isinstance(value, Decimal) else value


def run_tenant_query(sql: str, tenant_id: str) -> list[dict[str, Any]]:
    """Run validated SQL in a read-only transaction bound to one tenant.

    ``app.tenant_id`` drives row-level security for the reader role, and the
    statement timeout stops runaway queries. Both settings are transaction-local.
    """
    settings = get_settings()
    with analytics_engine().connect() as connection, connection.begin():
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        connection.execute(
            text(
                "SELECT set_config('app.tenant_id', :tenant_id, true), set_config('statement_timeout', :timeout, true)"
            ),
            {"tenant_id": tenant_id, "timeout": str(settings.query_timeout_seconds * 1000)},
        )
        result = connection.execute(text(sql), {"tenant_id": tenant_id})
        rows = result.mappings().fetchmany(settings.max_query_rows)
    return [{key: _json_value(value) for key, value in row.items()} for row in rows]
