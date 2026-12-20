-- Secure BI Copilot: schema for the managed, multi-tenant operating database.
--
-- Two database roles are used:
--   * the owner (POSTGRES_USER, e.g. secure_bi) runs migrations, auth and audit;
--   * secure_bi_reader (created in 003_reader_role.sh) executes model-generated
--     SQL. It can only SELECT analytics tables, and row-level security limits it
--     to the tenant set in the transaction-local setting app.tenant_id.
-- Row-level security is defence in depth: the API also rewrites every query so
-- each table reference is filtered by the server-bound tenant.

SET client_min_messages = warning;

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Identity and access --------------------------------------------------------

CREATE TABLE IF NOT EXISTS tenants (
    tenant_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_name TEXT NOT NULL,
    industry    TEXT NOT NULL DEFAULT 'Business services',
    plan        TEXT NOT NULL DEFAULT 'trial',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS roles (
    role_id   SERIAL PRIMARY KEY,
    role_name TEXT NOT NULL UNIQUE
);

INSERT INTO roles (role_name) VALUES
    ('sales_manager'), ('operations_manager'), ('hr_manager'), ('security_admin'), ('tenant_admin')
ON CONFLICT (role_name) DO NOTHING;

CREATE TABLE IF NOT EXISTS app_users (
    user_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    UUID NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    email        TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS app_users_tenant_idx ON app_users (tenant_id);

CREATE TABLE IF NOT EXISTS user_role_assignments (
    user_id UUID NOT NULL REFERENCES app_users(user_id) ON DELETE CASCADE,
    role_id INTEGER NOT NULL REFERENCES roles(role_id),
    PRIMARY KEY (user_id, role_id)
);

CREATE TABLE IF NOT EXISTS auth_accounts (
    user_id       UUID PRIMARY KEY REFERENCES app_users(user_id) ON DELETE CASCADE,
    password_hash TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS copilot_audit_events (
    event_id   UUID PRIMARY KEY,
    tenant_id  UUID NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    user_id    UUID REFERENCES app_users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    event_type TEXT NOT NULL,
    decision   TEXT NOT NULL,
    trace_id   TEXT NOT NULL,
    metadata   JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS copilot_audit_events_tenant_idx ON copilot_audit_events (tenant_id, created_at DESC);

-- Sales ----------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS customers (
    customer_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     UUID NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    customer_name TEXT NOT NULL,
    segment       TEXT NOT NULL,
    region        TEXT NOT NULL,
    email         TEXT,
    phone         TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS customers_tenant_idx ON customers (tenant_id);

CREATE TABLE IF NOT EXISTS products (
    product_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    UUID NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    sku          TEXT NOT NULL,
    product_name TEXT NOT NULL,
    category     TEXT NOT NULL,
    unit_cost    NUMERIC(12, 2) NOT NULL,
    list_price   NUMERIC(12, 2) NOT NULL,
    active       BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (tenant_id, sku)
);

CREATE TABLE IF NOT EXISTS warehouses (
    warehouse_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      UUID NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    warehouse_name TEXT NOT NULL,
    region         TEXT NOT NULL,
    capacity_units INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS warehouses_tenant_idx ON warehouses (tenant_id);

CREATE TABLE IF NOT EXISTS orders (
    order_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    customer_id     UUID NOT NULL REFERENCES customers(customer_id),
    warehouse_id    UUID NOT NULL REFERENCES warehouses(warehouse_id),
    order_date      DATE NOT NULL,
    channel         TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('pending', 'paid', 'shipped', 'delivered', 'cancelled', 'refunded')),
    subtotal        NUMERIC(12, 2) NOT NULL DEFAULT 0,
    discount_amount NUMERIC(12, 2) NOT NULL DEFAULT 0,
    shipping_fee    NUMERIC(12, 2) NOT NULL DEFAULT 0,
    total_amount    NUMERIC(12, 2) NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS orders_tenant_date_idx ON orders (tenant_id, order_date);

CREATE TABLE IF NOT EXISTS order_items (
    order_item_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id      UUID NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    product_id    UUID NOT NULL REFERENCES products(product_id),
    quantity      INTEGER NOT NULL CHECK (quantity > 0),
    unit_price    NUMERIC(12, 2) NOT NULL,
    unit_cost     NUMERIC(12, 2) NOT NULL,
    line_discount NUMERIC(12, 2) NOT NULL DEFAULT 0,
    line_total    NUMERIC(12, 2) NOT NULL
);
CREATE INDEX IF NOT EXISTS order_items_order_idx ON order_items (order_id);

CREATE TABLE IF NOT EXISTS payments (
    payment_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id   UUID NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    paid_at    TIMESTAMPTZ,
    method     TEXT NOT NULL,
    status     TEXT NOT NULL,
    amount     NUMERIC(12, 2) NOT NULL
);
CREATE INDEX IF NOT EXISTS payments_order_idx ON payments (order_id);

CREATE TABLE IF NOT EXISTS shipments (
    shipment_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id      UUID NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    carrier       TEXT NOT NULL,
    shipped_at    TIMESTAMPTZ,
    delivered_at  TIMESTAMPTZ,
    promised_date DATE NOT NULL,
    status        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS shipments_order_idx ON shipments (order_id);

CREATE TABLE IF NOT EXISTS returns (
    return_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id      UUID NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    returned_at   TIMESTAMPTZ NOT NULL,
    reason        TEXT NOT NULL,
    refund_amount NUMERIC(12, 2) NOT NULL,
    status        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS returns_order_idx ON returns (order_id);

-- Operations -----------------------------------------------------------------

CREATE TABLE IF NOT EXISTS inventory_snapshots (
    snapshot_id    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      UUID NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    warehouse_id   UUID NOT NULL REFERENCES warehouses(warehouse_id),
    product_id     UUID NOT NULL REFERENCES products(product_id),
    snapshot_date  DATE NOT NULL,
    on_hand_units  INTEGER NOT NULL,
    reserved_units INTEGER NOT NULL,
    reorder_point  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS inventory_snapshots_tenant_idx ON inventory_snapshots (tenant_id, snapshot_date);

CREATE TABLE IF NOT EXISTS support_tickets (
    ticket_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    customer_id      UUID REFERENCES customers(customer_id),
    order_id         UUID REFERENCES orders(order_id),
    created_at       TIMESTAMPTZ NOT NULL,
    channel          TEXT NOT NULL,
    priority         TEXT NOT NULL,
    category         TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('open', 'pending', 'resolved', 'closed')),
    resolution_hours NUMERIC(8, 1)
);
CREATE INDEX IF NOT EXISTS support_tickets_tenant_idx ON support_tickets (tenant_id);

-- HR -------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS employees (
    employee_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    employee_name     TEXT NOT NULL,
    department        TEXT NOT NULL,
    job_title         TEXT NOT NULL,
    region            TEXT NOT NULL,
    hired_at          DATE NOT NULL,
    employment_status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS employees_tenant_idx ON employees (tenant_id);

CREATE TABLE IF NOT EXISTS payroll (
    payroll_id  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id UUID NOT NULL REFERENCES employees(employee_id) ON DELETE CASCADE,
    pay_period  DATE NOT NULL,
    base_salary NUMERIC(12, 2) NOT NULL,
    bonus       NUMERIC(12, 2) NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS payroll_employee_idx ON payroll (employee_id);

-- Views (security_invoker keeps row-level security of the caller) -------------

CREATE OR REPLACE VIEW v_sales_daily WITH (security_invoker = true) AS
SELECT tenant_id,
       order_date AS day,
       channel,
       COUNT(*) AS order_count,
       ROUND(SUM(total_amount), 2) AS revenue
FROM orders
WHERE status NOT IN ('cancelled', 'refunded')
GROUP BY tenant_id, order_date, channel;

CREATE OR REPLACE VIEW v_inventory_risk WITH (security_invoker = true) AS
SELECT s.tenant_id,
       s.snapshot_date,
       w.region,
       p.category,
       p.sku,
       s.on_hand_units,
       s.reserved_units,
       s.reorder_point,
       (s.on_hand_units - s.reserved_units) < s.reorder_point AS at_risk
FROM inventory_snapshots s
JOIN warehouses w ON w.warehouse_id = s.warehouse_id
JOIN products p ON p.product_id = s.product_id
WHERE s.snapshot_date = (
    SELECT MAX(latest.snapshot_date) FROM inventory_snapshots latest WHERE latest.tenant_id = s.tenant_id
);

-- Row-level security for the analytics reader --------------------------------
-- Policies apply to secure_bi_reader only; the owner bypasses RLS as table owner.

DO $$
DECLARE
    table_name TEXT;
BEGIN
    FOREACH table_name IN ARRAY ARRAY['customers', 'products', 'warehouses', 'orders', 'inventory_snapshots', 'support_tickets', 'employees']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', table_name);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I FOR SELECT USING (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), '''')::uuid)',
            table_name
        );
    END LOOP;

    FOREACH table_name IN ARRAY ARRAY['order_items', 'payments', 'shipments', 'returns']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', table_name);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %1$I FOR SELECT USING (EXISTS (SELECT 1 FROM orders o WHERE o.order_id = %1$I.order_id))',
            table_name
        );
    END LOOP;

    ALTER TABLE payroll ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS tenant_isolation ON payroll;
    CREATE POLICY tenant_isolation ON payroll FOR SELECT
        USING (EXISTS (SELECT 1 FROM employees e WHERE e.employee_id = payroll.employee_id));
END
$$;
