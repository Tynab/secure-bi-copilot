"""Policy for SQL written by the language model.

The guard does not trust the model to filter by tenant. It parses the query,
rejects anything that is not one read-only SELECT over the role's catalog, and
then replaces every table reference with a subquery that is already filtered
by the server-bound ``:tenant_id`` parameter. A query such as
``SELECT * FROM payroll WHERE :tenant_id IS NOT NULL`` therefore still returns
only the caller's tenant.
"""

from __future__ import annotations

import re

from sqlglot import exp, parse
from sqlglot.errors import SqlglotError

DIALECT = "postgres"
TENANT_PARAM = "tenant_id"

# How each analytics table is tied to a tenant. Tables with their own
# tenant_id column are filtered directly; child tables are filtered through
# the parent that owns the tenant_id.
TENANT_COLUMN_TABLES = {
    "orders",
    "products",
    "customers",
    "warehouses",
    "inventory_snapshots",
    "support_tickets",
    "employees",
    "v_sales_daily",
    "v_inventory_risk",
}
PARENT_SCOPED_TABLES = {
    "order_items": ("orders", "order_id"),
    "payments": ("orders", "order_id"),
    "shipments": ("orders", "order_id"),
    "returns": ("orders", "order_id"),
    "payroll": ("employees", "employee_id"),
}
SCOPED_TABLES = TENANT_COLUMN_TABLES | set(PARENT_SCOPED_TABLES)

# Statement or clause types that can change data, take locks or run commands.
_FORBIDDEN_NODE_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Drop",
    "Create",
    "Alter",
    "AlterTable",
    "Command",
    "Copy",
    "Set",
    "Transaction",
    "Commit",
    "Rollback",
    "Grant",
    "Into",
    "Lock",
    "Use",
    "Pragma",
    "LoadData",
    "Describe",
    "TruncateTable",
    "Analyze",
)
FORBIDDEN_NODES = tuple(getattr(exp, name) for name in _FORBIDDEN_NODE_NAMES if hasattr(exp, name))

# Functions sqlglot does not model itself must be on this list. Server
# functions (pg_*, dblink, set_config, ...) are therefore rejected.
ALLOWED_ANONYMOUS_FUNCTIONS = {
    "to_char",
    "to_date",
    "to_timestamp",
    "to_number",
    "date_part",
    "date_trunc",
    "age",
    "justify_days",
    "justify_hours",
    "justify_interval",
    "make_date",
    "make_interval",
    "initcap",
    "split_part",
    "btrim",
    "ltrim",
    "rtrim",
    "replace",
    "translate",
    "string_agg",
    "array_agg",
    "percentile_cont",
    "percentile_disc",
    "mode",
    "width_bucket",
    "ntile",
    "cume_dist",
    "percent_rank",
    "dense_rank",
    "rank",
    "row_number",
    "lag",
    "lead",
    "first_value",
    "last_value",
    "nth_value",
    "greatest",
    "least",
    "nullif",
    "coalesce",
    "round",
    "trunc",
    "ceil",
    "ceiling",
    "floor",
    "abs",
    "sign",
    "mod",
    "power",
    "sqrt",
    "stddev",
    "stddev_pop",
    "stddev_samp",
    "variance",
    "var_pop",
    "var_samp",
    "corr",
    "bool_and",
    "bool_or",
    "every",
    "extract",
    "concat",
    "concat_ws",
    "length",
    "lower",
    "upper",
    "left",
    "right",
    "substring",
    "position",
    "now",
    "current_date",
}
FORBIDDEN_FUNCTION_NAMES = {
    # Functions that can build arbitrarily large values or row sets from a tiny query.
    "repeat",
    "lpad",
    "rpad",
    "generate_series",
    "array_fill",
    "set_config",
    "current_setting",
    "dblink",
    "dblink_exec",
    "query_to_xml",
    "query_to_xml_and_xmlschema",
    "table_to_xml",
    "cursor_to_xml",
    "lo_import",
    "lo_export",
    "lo_get",
    "lo_open",
    "version",
    "inet_server_addr",
    "inet_client_addr",
}

_PLACEHOLDER_PATTERN = re.compile(r"%\(" + TENANT_PARAM + r"\)s")


class UnsafeQueryError(ValueError):
    """The SQL draft breaks the read-only, catalog or tenant policy."""


def _is_anonymous(node: exp.Func) -> bool:
    return type(node).__name__.startswith("Anonymous")


def _function_names(node: exp.Func) -> set[str]:
    """Every name a function node can go by.

    sqlglot maps many PostgreSQL functions to generic classes (``LPAD`` becomes
    ``Pad``), and the mapping changes between releases, so the class name, its
    SQL name and the name rendered back for PostgreSQL are all checked.
    """
    names = {node.key.lower(), node.sql_name().lower()}
    if _is_anonymous(node):
        names.add(str(node.this if isinstance(node.this, str) else node.name).lower())
    rendered = node.sql(dialect=DIALECT).split("(", 1)[0].strip().lower()
    if rendered:
        names.add(rendered)
    return names


def _check_functions(expression: exp.Expression) -> None:
    for node in expression.find_all(exp.Func):
        names = _function_names(node)
        blocked = sorted(name for name in names if name.startswith("pg_") or name in FORBIDDEN_FUNCTION_NAMES)
        if blocked:
            raise UnsafeQueryError(f"Function {blocked[0]} is not allowed")
        if _is_anonymous(node) and not names & ALLOWED_ANONYMOUS_FUNCTIONS:
            raise UnsafeQueryError(f"Function {min(names)} is not allowed")


def _check_parameters(expression: exp.Expression) -> None:
    for node in expression.find_all(exp.Placeholder):
        if str(node.name) != TENANT_PARAM:
            raise UnsafeQueryError("Only the server-bound :tenant_id parameter is allowed")
    if any(True for _ in expression.find_all(exp.Parameter)):
        raise UnsafeQueryError("Query parameters are not allowed")


def _tenant_filter(column: exp.Expression) -> exp.Expression:
    return exp.EQ(this=column, expression=exp.Placeholder(this=TENANT_PARAM))


def _scoped_source(table_name: str) -> exp.Select:
    inner = exp.to_identifier("_scoped")
    if table_name in TENANT_COLUMN_TABLES:
        return (
            exp.select(exp.Star())
            .from_(exp.alias_(exp.to_table(table_name), inner, table=True))
            .where(_tenant_filter(exp.column(TENANT_PARAM, table=inner)))
        )
    parent, key = PARENT_SCOPED_TABLES[table_name]
    parent_alias = exp.to_identifier("_tenant_parent")
    membership = (
        exp.select(exp.Literal.number(1))
        .from_(exp.alias_(exp.to_table(parent), parent_alias, table=True))
        .where(exp.EQ(this=exp.column(key, table=parent_alias), expression=exp.column(key, table=inner)))
        .where(_tenant_filter(exp.column(TENANT_PARAM, table=parent_alias)))
    )
    return (
        exp.select(exp.Star())
        .from_(exp.alias_(exp.to_table(table_name), inner, table=True))
        .where(exp.Exists(this=membership))
    )


def _apply_limit(expression: exp.Expression, max_rows: int) -> None:
    limit = expression.args.get("limit")
    if isinstance(limit, exp.Limit):
        value = limit.expression
        if isinstance(value, exp.Literal) and value.is_int and int(value.this) <= max_rows:
            return
    expression.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))


def enforce_policy(sql: str, allowed_tables: set[str], max_rows: int) -> str:
    """Validate a model SQL draft and return a tenant-scoped, row-capped query.

    The result uses SQLAlchemy's ``:tenant_id`` bind parameter and must be run
    with the caller's tenant id.
    """
    candidate = sql.strip().rstrip(";").strip()
    if not candidate:
        raise UnsafeQueryError("SQL is empty")
    try:
        statements = [statement for statement in parse(candidate, read=DIALECT) if statement is not None]
    except SqlglotError as exc:
        raise UnsafeQueryError(f"Invalid SQL: {exc}") from exc
    if len(statements) != 1:
        raise UnsafeQueryError("Only one SQL statement is allowed")
    expression = statements[0]
    if not isinstance(expression, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise UnsafeQueryError("Only SELECT queries are allowed")
    if isinstance(expression, FORBIDDEN_NODES) or any(expression.find(kind) for kind in FORBIDDEN_NODES):
        raise UnsafeQueryError("Only read-only SQL is allowed")
    if expression.args.get("into") or expression.args.get("locks"):
        raise UnsafeQueryError("SELECT INTO and row locks are not allowed")

    _check_functions(expression)
    _check_parameters(expression)

    cte_names = {cte.alias_or_name.lower() for cte in expression.find_all(exp.CTE)}
    if cte_names & SCOPED_TABLES:
        raise UnsafeQueryError("A CTE may not reuse the name of a table")

    tables = list(expression.find_all(exp.Table))
    referenced: set[str] = set()
    for table in tables:
        if not isinstance(table.this, exp.Identifier):
            raise UnsafeQueryError("Table functions are not allowed")
        if table.args.get("db") or table.args.get("catalog"):
            raise UnsafeQueryError("Use unqualified table names")
        name = table.name.lower()
        if name in cte_names:
            continue
        if name not in allowed_tables or name not in SCOPED_TABLES:
            raise UnsafeQueryError(f"Unauthorized table: {name}")
        referenced.add(name)
    if not referenced:
        raise UnsafeQueryError("The query must read from at least one permitted table")

    for table in tables:
        name = table.name.lower()
        if name in cte_names:
            continue
        alias = table.alias or table.name
        table.replace(exp.Subquery(this=_scoped_source(name), alias=exp.TableAlias(this=exp.to_identifier(alias))))

    _apply_limit(expression, max_rows)
    return _PLACEHOLDER_PATTERN.sub(":" + TENANT_PARAM, expression.sql(dialect=DIALECT))


def referenced_tables(sql: str) -> list[str]:
    """Tables a scoped query reads, for audit metadata."""
    try:
        expression = parse(sql, read=DIALECT)[0]
    except (SqlglotError, IndexError):
        return []
    if expression is None:
        return []
    return sorted({table.name.lower() for table in expression.find_all(exp.Table)} & SCOPED_TABLES)
