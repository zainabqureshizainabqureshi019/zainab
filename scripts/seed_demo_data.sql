-- Smart Inventory: additive, clearly labelled demo data
-- Run against the Neon production branch ONLY after confirming you want demo sales included in live dashboard totals.
-- Additive transaction: preserves existing business records; a second run stops on demo markers to prevent duplicates.
BEGIN;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema='public' AND table_name='products' AND column_name='sku'
  ) OR NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema='public' AND table_name='inventory' AND column_name='quantity'
  ) OR NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema='public' AND table_name='sales' AND column_name='user_id'
  ) THEN
    RAISE EXCEPTION 'Database schema does not match the expected Smart Inventory structure; no data was added.';
  END IF;

  IF EXISTS (SELECT 1 FROM public.products WHERE sku LIKE 'DEMO-2026-%')
     OR EXISTS (SELECT 1 FROM public.customers WHERE name LIKE 'DEMO - Smart Inventory%')
     OR EXISTS (SELECT 1 FROM public.suppliers WHERE name = 'DEMO - Smart Inventory Sample Supplier') THEN
    RAISE EXCEPTION 'Demo marker already exists. Stopping to prevent duplicate or partial seeding.';
  END IF;

  IF NOT EXISTS (SELECT 1 FROM public.users WHERE role='admin') THEN
    RAISE EXCEPTION 'No admin account found; no demo data was added.';
  END IF;
END $$;

INSERT INTO public.categories (name)
VALUES ('Dairy'), ('Beverages'), ('Snacks'), ('Personal Care'), ('Household')
ON CONFLICT (name) DO NOTHING;

INSERT INTO public.suppliers (name, phone, address)
VALUES (
  'DEMO - Smart Inventory Sample Supplier',
  '03000000000',
  'DEMO DATA ONLY - Pakistan'
);

CREATE TEMP TABLE _demo_supplier ON COMMIT DROP AS
SELECT supplier_id
FROM public.suppliers
WHERE name='DEMO - Smart Inventory Sample Supplier'
ORDER BY supplier_id DESC
LIMIT 1;

INSERT INTO public.customers (name, phone)
VALUES
  ('DEMO - Smart Inventory Customer 01', '03000000001'),
  ('DEMO - Smart Inventory Customer 02', '03000000002'),
  ('DEMO - Smart Inventory Customer 03', '03000000003'),
  ('DEMO - Smart Inventory Customer 04', '03000000004');

CREATE TEMP TABLE _demo_customers ON COMMIT DROP AS
SELECT customer_id, name
FROM public.customers
WHERE name LIKE 'DEMO - Smart Inventory Customer %';

INSERT INTO public.products
  (name, sku, category_id, supplier_id, cost_price, sale_price, reorder_level, active)
SELECT v.name, v.sku, c.category_id, s.supplier_id,
       v.cost_price, v.sale_price, 5, TRUE
FROM (VALUES
  ('Demo Milk 1L',       'DEMO-2026-MILK-001',     'Dairy',         180.00::numeric, 220.00::numeric),
  ('Demo Tea Pack',      'DEMO-2026-TEA-001',      'Beverages',     280.00::numeric, 340.00::numeric),
  ('Demo Biscuits',      'DEMO-2026-BISCUIT-001',  'Snacks',         80.00::numeric, 110.00::numeric),
  ('Demo Shampoo',       'DEMO-2026-SHAMPOO-001',  'Personal Care', 250.00::numeric, 310.00::numeric),
  ('Demo Detergent',     'DEMO-2026-DETERGENT-001','Household',     200.00::numeric, 260.00::numeric),
  ('Demo Juice 1L',      'DEMO-2026-JUICE-001',    'Beverages',     120.00::numeric, 160.00::numeric)
) AS v(name, sku, category_name, cost_price, sale_price)
JOIN public.categories c ON c.name=v.category_name
CROSS JOIN _demo_supplier s;

CREATE TEMP TABLE _demo_products ON COMMIT DROP AS
SELECT product_id, sku, cost_price, sale_price
FROM public.products
WHERE sku LIKE 'DEMO-2026-%';

INSERT INTO public.inventory (product_id, quantity)
SELECT product_id, 30
FROM _demo_products;

CREATE TEMP TABLE _demo_purchase (purchase_id BIGINT) ON COMMIT DROP;
WITH inserted AS (
  INSERT INTO public.purchases (supplier_id, notes, total_amount)
  SELECT supplier_id,
         'DEMO DATA ONLY - pakistani-supermarket-sample-v2',
         (SELECT SUM(cost_price * 30) FROM _demo_products)
  FROM _demo_supplier
  RETURNING purchase_id
)
INSERT INTO _demo_purchase SELECT purchase_id FROM inserted;

INSERT INTO public.purchase_items (purchase_id, product_id, quantity, unit_cost)
SELECT pu.purchase_id, p.product_id, 30, p.cost_price
FROM _demo_purchase pu
CROSS JOIN _demo_products p;

CREATE TEMP TABLE _demo_sale_plan ON COMMIT DROP AS
SELECT c.customer_id, p.product_id, p.sale_price, 2::integer AS quantity
FROM _demo_customers c
JOIN _demo_products p ON
  (c.name LIKE '%01' AND p.sku='DEMO-2026-MILK-001') OR
  (c.name LIKE '%02' AND p.sku='DEMO-2026-TEA-001') OR
  (c.name LIKE '%03' AND p.sku='DEMO-2026-BISCUIT-001') OR
  (c.name LIKE '%04' AND p.sku='DEMO-2026-JUICE-001');

CREATE TEMP TABLE _demo_sales (
  sale_id BIGINT,
  customer_id BIGINT
) ON COMMIT DROP;
WITH inserted AS (
  INSERT INTO public.sales (customer_id, user_id, payment_method, total_amount)
  SELECT plan.customer_id, admin.user_id, 'Cash',
         plan.sale_price * plan.quantity
  FROM _demo_sale_plan plan
  CROSS JOIN LATERAL (
    SELECT user_id FROM public.users WHERE role='admin' ORDER BY user_id LIMIT 1
  ) admin
  RETURNING sale_id, customer_id
)
INSERT INTO _demo_sales SELECT sale_id, customer_id FROM inserted;

INSERT INTO public.sale_items (sale_id, product_id, quantity, unit_price)
SELECT s.sale_id, plan.product_id, plan.quantity, plan.sale_price
FROM _demo_sales s
JOIN _demo_sale_plan plan USING (customer_id);

UPDATE public.inventory i
SET quantity = i.quantity - plan.quantity,
    updated_at = NOW()
FROM _demo_sale_plan plan
WHERE i.product_id = plan.product_id;

-- Final safety assertion: all six demo products have inventory rows.
DO $$
BEGIN
  IF (SELECT COUNT(*) FROM _demo_products) <> 6
     OR (SELECT COUNT(*) FROM _demo_sales) <> 4
     OR (SELECT COUNT(*) FROM public.inventory i JOIN _demo_products p USING(product_id)) <> 6 THEN
    RAISE EXCEPTION 'Demo seed verification failed; transaction will roll back.';
  END IF;
END $$;

COMMIT;

-- Expected additions: 1 supplier, 4 customers, 6 products, 6 inventory rows,
-- 1 purchase with 6 purchase items, and 4 clearly labelled demo sales.
