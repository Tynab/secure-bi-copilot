"""Database engines and the tenant-scoped, read-only query runner."""

from __future__ import annotations

import json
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


class ResultTooLargeError(ValueError):
    """The query result is larger than MAX_RESULT_BYTES."""


def _row_size(row: dict[str, Any]) -> int:
    return len(json.dumps(row, default=str, ensure_ascii=False).encode())


def run_tenant_query(sql: str, tenant_id: str) -> list[dict[str, Any]]:
    """Run validated SQL in a read-only transaction bound to one tenant.

    ``app.tenant_id`` drives row-level security for the reader role, and the
    statement timeout stops runaway queries. Both settings are transaction-local.
    Rows are streamed from a server-side cursor and counted as they arrive, so a
    wide or long result is stopped at MAX_QUERY_ROWS / MAX_RESULT_BYTES instead
    of being buffered whole in the API process.
    """
    settings = get_settings()
    rows: list[dict[str, Any]] = []
    total_bytes = 0
    with analytics_engine().connect() as connection, connection.begin():
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        connection.execute(
            text(
                "SELECT set_config('app.tenant_id', :tenant_id, true), set_config('statement_timeout', :timeout, true)"
            ),
            {"tenant_id": tenant_id, "timeout": str(settings.query_timeout_seconds * 1000)},
        )
        result = connection.execution_options(stream_results=True, max_row_buffer=100).execute(
            text(sql), {"tenant_id": tenant_id}
        )
        try:
            for mapping in result.mappings():
                row = {key: _json_value(value) for key, value in mapping.items()}
                total_bytes += _row_size(row)
                if total_bytes > settings.max_result_bytes:
                    raise ResultTooLargeError(
                        "The query result is too large; aggregate the data or select fewer columns and rows"
                    )
                rows.append(row)
                if len(rows) >= settings.max_query_rows:
                    break
        finally:
            result.close()
    return rows
