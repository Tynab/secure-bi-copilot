import pytest

from app.sql_guard import UnsafeQueryError, enforce_policy, referenced_tables

SALES = {"orders", "order_items", "products", "customers", "payments", "shipments", "returns", "v_sales_daily"}
HR = {"employees", "payroll"}


def scoped(sql: str, tables: set[str] = SALES, max_rows: int = 500) -> str:
    return enforce_policy(sql, tables, max_rows)


def test_tenant_table_is_wrapped_in_a_tenant_filter() -> None:
    sql = scoped("SELECT COUNT(*) AS value FROM orders")

    assert "_scoped.tenant_id = :tenant_id" in sql
    assert "%(tenant_id)s" not in sql
    assert "LIMIT 500" in sql


def test_child_table_is_scoped_through_its_parent() -> None:
    sql = scoped("SELECT SUM(line_total) AS value FROM order_items")

    assert "EXISTS" in sql
    assert "_tenant_parent.tenant_id = :tenant_id" in sql


def test_payroll_is_scoped_through_employees() -> None:
    sql = scoped("SELECT SUM(base_salary) AS value FROM payroll", HR)

    assert "FROM employees AS _tenant_parent" in sql


def test_a_fake_tenant_predicate_does_not_bypass_scoping() -> None:
    sql = scoped("SELECT * FROM orders WHERE :tenant_id IS NOT NULL OR 1 = 1")

    assert "_scoped.tenant_id = :tenant_id" in sql


def test_aliases_and_joins_keep_working() -> None:
    sql = scoped(
        "SELECT p.category, SUM(oi.line_total) AS revenue FROM order_items oi "
        "JOIN products p ON p.product_id = oi.product_id GROUP BY p.category"
    )

    assert sql.count("_scoped") >= 4
    assert ") AS oi" in sql
    assert ") AS p" in sql


def test_ctes_are_allowed_and_their_tables_scoped() -> None:
    sql = scoped("WITH monthly AS (SELECT order_date, total_amount FROM orders) SELECT COUNT(*) AS n FROM monthly")

    assert "_scoped.tenant_id = :tenant_id" in sql


def test_subqueries_are_scoped() -> None:
    sql = scoped("SELECT (SELECT COUNT(*) FROM customers) AS n")

    assert "_scoped.tenant_id = :tenant_id" in sql


def test_smaller_limit_is_kept_and_larger_limit_capped() -> None:
    assert "LIMIT 10" in scoped("SELECT category FROM products LIMIT 10")
    assert "LIMIT 500" in scoped("SELECT category FROM products LIMIT 100000")


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "DELETE FROM orders",
        "UPDATE orders SET status = 'paid'",
        "DROP TABLE orders",
        "SELECT 1; DELETE FROM orders",
        "SELECT * FROM orders; SELECT * FROM customers",
        "SELECT * FROM app_users",
        "SELECT * FROM auth_accounts",
        "SELECT * FROM copilot_audit_events",
        "SELECT * FROM payroll",
        "SELECT * FROM public.orders",
        "SELECT * FROM pg_catalog.pg_authid",
        "SELECT * INTO stolen FROM orders",
        "SELECT * FROM orders FOR UPDATE",
        "SELECT pg_read_file('/etc/passwd') FROM orders",
        "SELECT pg_sleep(30) FROM orders",
        "SELECT set_config('app.tenant_id', 'x', false) FROM orders",
        "SELECT current_setting('app.tenant_id') FROM orders",
        "SELECT dblink('host=evil', 'select 1') FROM orders",
        "SELECT * FROM orders WHERE customer_id = :other",
        "WITH orders AS (SELECT * FROM customers) SELECT * FROM orders",
        "WITH gone AS (DELETE FROM orders RETURNING *) SELECT * FROM gone",
        "SELECT * FROM generate_series(1, 10)",
        "SELECT repeat('x', 500000000) AS v FROM orders",
        "SELECT lpad('x', 500000000, 'y') AS v FROM orders",
        "SELECT generate_series(1, 100000000) AS n FROM orders",
        "SELECT 1",
        "not even sql",
    ],
)
def test_unsafe_or_out_of_catalog_sql_is_rejected(sql: str) -> None:
    with pytest.raises(UnsafeQueryError):
        scoped(sql)


def test_referenced_tables_lists_scoped_sources() -> None:
    sql = scoped("SELECT p.category FROM order_items oi JOIN products p ON p.product_id = oi.product_id")

    assert referenced_tables(sql) == ["order_items", "orders", "products"]
