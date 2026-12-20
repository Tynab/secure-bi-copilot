#!/bin/sh
# Creates the least-privilege role that executes model-generated SQL.
# It can SELECT only the analytics tables and views; row-level security in
# 001_schema.sql limits every row to the tenant in app.tenant_id.
set -eu

: "${SECURE_BI_READER_PASSWORD:?SECURE_BI_READER_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v reader_password="$SECURE_BI_READER_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE secure_bi_reader LOGIN PASSWORD %L', :'reader_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'secure_bi_reader') \gexec
SELECT format('ALTER ROLE secure_bi_reader LOGIN PASSWORD %L', :'reader_password') \gexec
ALTER ROLE secure_bi_reader SET statement_timeout = '20s';
ALTER ROLE secure_bi_reader SET default_transaction_read_only = on;

SELECT format('GRANT CONNECT ON DATABASE %I TO secure_bi_reader', current_database()) \gexec
GRANT USAGE ON SCHEMA public TO secure_bi_reader;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM secure_bi_reader;
GRANT SELECT ON
    orders, order_items, products, customers, payments, shipments, returns,
    inventory_snapshots, warehouses, support_tickets, employees, payroll,
    v_sales_daily, v_inventory_risk
TO secure_bi_reader;
SQL
