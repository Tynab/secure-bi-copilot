-- Demo data: two fictional tenants with one user per role.
-- Users are <role>.<tenant slug>@example.test. Their passwords are created by the
-- API on start-up only when DEMO_ACCOUNTS_ENABLED=true (see README).
-- The data is generated with a fixed random seed, so every fresh database has
-- the same figures.

CREATE TEMP TABLE demo_tenants (slug TEXT PRIMARY KEY, tenant_id UUID NOT NULL, tenant_name TEXT NOT NULL, industry TEXT NOT NULL, scale NUMERIC NOT NULL);
INSERT INTO demo_tenants VALUES
    ('northstar', '11111111-1111-4111-8111-111111111111', 'Northstar Retail', 'Retail', 1.0),
    ('bluepeak',  '22222222-2222-4222-8222-222222222222', 'Bluepeak Outdoor', 'Retail', 0.6);

INSERT INTO tenants (tenant_id, tenant_name, industry, plan, created_at)
SELECT tenant_id, tenant_name, industry, 'enterprise', TIMESTAMPTZ '2024-11-01 00:00:00+00' FROM demo_tenants
ON CONFLICT (tenant_id) DO NOTHING;

INSERT INTO app_users (tenant_id, email, display_name, status, created_at)
SELECT t.tenant_id,
       r.role_name || '.' || t.slug || '@example.test',
       initcap(replace(r.role_name, '_', ' ')) || ' (' || t.tenant_name || ')',
       'active',
       TIMESTAMPTZ '2024-11-01 00:00:00+00'
FROM demo_tenants t CROSS JOIN roles r
ON CONFLICT (email) DO NOTHING;

INSERT INTO user_role_assignments (user_id, role_id)
SELECT u.user_id, r.role_id
FROM app_users u
JOIN roles r ON u.email LIKE r.role_name || '.%@example.test'
ON CONFLICT DO NOTHING;

-- Skip the operating data if it is already there (re-running this script).
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM orders) THEN
        RAISE NOTICE 'Demo operating data already present, skipping';
        RETURN;
    END IF;

    PERFORM setseed(0.2026);

    INSERT INTO warehouses (tenant_id, warehouse_name, region, capacity_units)
    SELECT t.tenant_id, region || ' DC', region, (20000 + floor(random() * 30000))::int
    FROM demo_tenants t CROSS JOIN unnest(ARRAY['North', 'South', 'East', 'West']) AS region;

    INSERT INTO products (tenant_id, sku, product_name, category, unit_cost, list_price, active)
    SELECT t.tenant_id,
           upper(left(t.slug, 3)) || '-' || lpad(n::text, 4, '0'),
           c.category || ' item ' || n,
           c.category,
           cost,
           round((cost * (1.35 + random() * 0.6))::numeric, 2),
           random() > 0.05
    FROM demo_tenants t
    CROSS JOIN generate_series(1, 48) AS n
    CROSS JOIN LATERAL (
        SELECT (ARRAY['Apparel', 'Footwear', 'Camping', 'Electronics', 'Home', 'Accessories'])[1 + (n % 6)] AS category,
               round((8 + random() * 140)::numeric, 2) AS cost
    ) c;

    INSERT INTO customers (tenant_id, customer_name, segment, region, email, phone, created_at)
    SELECT t.tenant_id,
           'Customer ' || t.slug || ' ' || n,
           (ARRAY['Consumer', 'SMB', 'Enterprise'])[1 + floor(random() * 3)::int],
           (ARRAY['North', 'South', 'East', 'West'])[1 + floor(random() * 4)::int],
           'customer' || n || '@' || t.slug || '.example.test',
           '+1-555-' || lpad((1000 + n)::text, 4, '0'),
           TIMESTAMPTZ '2024-12-01 00:00:00+00' + (random() * 500) * INTERVAL '1 day'
    FROM demo_tenants t CROSS JOIN LATERAL generate_series(1, (400 * t.scale)::int) AS n;

    -- Orders from January 2025 to November 2026 with mild growth and seasonality.
    INSERT INTO orders (tenant_id, customer_id, warehouse_id, order_date, channel, status, shipping_fee)
    SELECT t.tenant_id,
           (SELECT customer_id FROM customers c WHERE c.tenant_id = t.tenant_id ORDER BY random() + n * 0 LIMIT 1),
           (SELECT warehouse_id FROM warehouses w WHERE w.tenant_id = t.tenant_id ORDER BY random() + n * 0 LIMIT 1),
           d,
           (ARRAY['Online', 'Store', 'Marketplace', 'Wholesale'])[1 + floor(random() * 4)::int],
           CASE
               WHEN random() < 0.04 THEN 'cancelled'
               WHEN random() < 0.04 THEN 'refunded'
               WHEN d > DATE '2026-11-24' THEN 'paid'
               ELSE 'delivered'
           END,
           round((random() * 12)::numeric, 2)
    FROM demo_tenants t
    CROSS JOIN generate_series(DATE '2025-01-01', DATE '2026-11-30', INTERVAL '1 day') AS d
    CROSS JOIN LATERAL generate_series(
        1,
        greatest(1, round(t.scale * (4 + 2 * extract(month FROM d) / 12.0 + (extract(year FROM d) - 2025) * 1.5 + random() * 3)))::int
    ) AS n;

    INSERT INTO order_items (order_id, product_id, quantity, unit_price, unit_cost, line_discount, line_total)
    SELECT o.order_id, p.product_id, q.quantity, p.list_price, p.unit_cost, q.discount,
           round(p.list_price * q.quantity - q.discount, 2)
    FROM orders o
    -- The (o.order_id IS NULL) term is always 0; it ties each call to its order row
    -- so the planner draws a new line count per order.
    CROSS JOIN LATERAL generate_series(1, 1 + floor(random() * 3)::int + (o.order_id IS NULL)::int) AS line
    CROSS JOIN LATERAL (
        SELECT product_id, list_price, unit_cost FROM products p
        WHERE p.tenant_id = o.tenant_id AND line > 0
        ORDER BY random() LIMIT 1
    ) p
    CROSS JOIN LATERAL (
        SELECT (1 + floor(random() * 4))::int AS quantity,
               CASE WHEN random() < 0.2 THEN round((random() * 15)::numeric, 2) ELSE 0 END AS discount
        WHERE p.product_id IS NOT NULL
    ) q;

    UPDATE orders o
    SET subtotal = s.subtotal,
        discount_amount = s.discount,
        total_amount = s.subtotal + o.shipping_fee
    FROM (
        SELECT order_id, SUM(line_total) AS subtotal, SUM(line_discount) AS discount
        FROM order_items GROUP BY order_id
    ) s
    WHERE s.order_id = o.order_id;

    INSERT INTO payments (order_id, paid_at, method, status, amount)
    SELECT order_id,
           CASE WHEN status = 'cancelled' THEN NULL ELSE order_date + (random() * INTERVAL '6 hours') END,
           (ARRAY['Card', 'Bank transfer', 'Wallet', 'Cash on delivery'])[1 + floor(random() * 4)::int],
           CASE status WHEN 'cancelled' THEN 'voided' WHEN 'refunded' THEN 'refunded' ELSE 'captured' END,
           total_amount
    FROM orders;

    INSERT INTO shipments (order_id, carrier, shipped_at, delivered_at, promised_date, status)
    SELECT order_id,
           (ARRAY['FastShip', 'Parcelo', 'Northline'])[1 + floor(random() * 3)::int],
           order_date + INTERVAL '1 day',
           CASE WHEN status IN ('delivered', 'refunded') THEN order_date + (2 + floor(random() * 6)::int) * INTERVAL '1 day' END,
           order_date + 5,
           CASE WHEN status IN ('delivered', 'refunded') THEN 'delivered' ELSE 'in_transit' END
    FROM orders
    WHERE status <> 'cancelled';

    INSERT INTO returns (order_id, returned_at, reason, refund_amount, status)
    SELECT order_id,
           order_date + (8 + floor(random() * 20)::int) * INTERVAL '1 day',
           (ARRAY['Damaged', 'Wrong size', 'Not as described', 'Changed mind'])[1 + floor(random() * 4)::int],
           total_amount,
           'refunded'
    FROM orders
    WHERE status = 'refunded';

    -- Weekly inventory snapshots for the last 12 weeks of the data range.
    INSERT INTO inventory_snapshots (tenant_id, warehouse_id, product_id, snapshot_date, on_hand_units, reserved_units, reorder_point)
    SELECT w.tenant_id, w.warehouse_id, p.product_id, s::date,
           floor(random() * 400)::int,
           floor(random() * 60)::int,
           (40 + floor(random() * 80))::int
    FROM warehouses w
    JOIN products p ON p.tenant_id = w.tenant_id AND p.active
    CROSS JOIN generate_series(DATE '2026-09-07', DATE '2026-11-30', INTERVAL '7 days') AS s;

    INSERT INTO support_tickets (tenant_id, customer_id, order_id, created_at, channel, priority, category, status, resolution_hours)
    SELECT o.tenant_id, o.customer_id, o.order_id,
           o.order_date + (1 + floor(random() * 10)::int) * INTERVAL '1 day',
           (ARRAY['Email', 'Chat', 'Phone'])[1 + floor(random() * 3)::int],
           (ARRAY['low', 'medium', 'high', 'urgent'])[1 + floor(random() * 4)::int],
           x.category,
           x.status,
           CASE WHEN x.status IN ('resolved', 'closed') THEN round((1 + random() * x.slow)::numeric, 1) END
    FROM orders o
    CROSS JOIN LATERAL (
        SELECT (ARRAY['Delivery', 'Billing', 'Product quality', 'Returns', 'Account'])[1 + floor(random() * 5)::int] AS category,
               CASE WHEN o.order_date > DATE '2026-11-10' AND random() < 0.6 THEN (ARRAY['open', 'pending'])[1 + floor(random() * 2)::int]
                    ELSE (ARRAY['resolved', 'closed'])[1 + floor(random() * 2)::int] END AS status,
               (12 + random() * 60) AS slow
    ) x
    WHERE random() < 0.08;

    INSERT INTO employees (tenant_id, employee_name, department, job_title, region, hired_at, employment_status)
    SELECT t.tenant_id,
           'Employee ' || t.slug || ' ' || n,
           d.department,
           d.department || ' ' || (ARRAY['Associate', 'Specialist', 'Lead', 'Manager'])[1 + floor(random() * 4)::int],
           (ARRAY['North', 'South', 'East', 'West'])[1 + floor(random() * 4)::int],
           DATE '2019-01-01' + floor(random() * 2400)::int,
           CASE WHEN random() < 0.95 THEN 'active' ELSE 'on_leave' END
    FROM demo_tenants t
    CROSS JOIN LATERAL generate_series(1, (80 * t.scale)::int) AS n
    CROSS JOIN LATERAL (
        SELECT (ARRAY['Sales', 'Operations', 'Support', 'Finance', 'People', 'Technology'])[1 + (n % 6)] AS department
    ) d;

    INSERT INTO payroll (employee_id, pay_period, base_salary, bonus)
    SELECT e.employee_id, period::date, b.base, CASE WHEN extract(month FROM period) IN (6, 12) THEN round(b.base * 0.25, 2) ELSE 0 END
    FROM employees e
    CROSS JOIN LATERAL (SELECT round((3200 + random() * 5800)::numeric, 2) AS base WHERE e.employee_id IS NOT NULL) b
    CROSS JOIN generate_series(DATE '2025-12-01', DATE '2026-11-01', INTERVAL '1 month') AS period;
END
$$;

DROP TABLE demo_tenants;
