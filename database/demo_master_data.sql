-- Demo master data for Smart Inventory presentation.
-- Safe to re-run: uses stable SKUs, supplier names, and customer phone numbers.
-- Existing users, sales, purchases, and existing inventory quantities are preserved.
-- Run against a BACKUP / Neon branch first. This script does not create sales or purchases.

BEGIN;

INSERT INTO suppliers (name, phone, address)
SELECT v.name, v.phone, v.address
FROM (VALUES
  ('Fresh Foods Suppliers', '03001110001', 'Multan'),
  ('City Wholesale Traders', '03001110002', 'Multan'),
  ('Al-Noor Distributors', '03001110003', 'Multan'),
  ('Daily Needs Supply Co.', '03001110004', 'Multan')
) AS v(name, phone, address)
WHERE NOT EXISTS (
  SELECT 1 FROM suppliers s WHERE s.name = v.name
);

INSERT INTO customers (name, phone)
SELECT v.name, v.phone
FROM (VALUES
  ('Ahmed Raza', '03001230001'),
  ('Ayesha Noor', '03001230002'),
  ('Usman Ali', '03001230003'),
  ('Fatima Khan', '03001230004'),
  ('Hassan Ahmed', '03001230005'),
  ('Maryam Aslam', '03001230006'),
  ('Bilal Hussain', '03001230007'),
  ('Sara Malik', '03001230008'),
  ('Hamza Iqbal', '03001230009'),
  ('Hira Shah', '03001230010'),
  ('Umar Farooq', '03001230011'),
  ('Noor Fatima', '03001230012')
) AS v(name, phone)
WHERE NOT EXISTS (
  SELECT 1 FROM customers c WHERE c.phone = v.phone
);

INSERT INTO products
  (name, sku, category_id, supplier_id, cost_price, sale_price, reorder_level)
SELECT
  v.name, v.sku, c.category_id, s.supplier_id,
  v.cost_price, v.sale_price, 5
FROM (VALUES
  ('Rice 1kg', 'DEMO-RICE-001', 'Household', 'City Wholesale Traders', 250, 300),
  ('Sugar 1kg', 'DEMO-SUGAR-001', 'Household', 'City Wholesale Traders', 140, 170),
  ('Flour 1kg', 'DEMO-FLOUR-001', 'Household', 'City Wholesale Traders', 120, 150),
  ('Cooking Oil 1L', 'DEMO-OIL-001', 'Household', 'Fresh Foods Suppliers', 480, 540),
  ('Yogurt 500g', 'DEMO-YOGURT-001', 'Dairy', 'Fresh Foods Suppliers', 130, 160),
  ('Butter 200g', 'DEMO-BUTTER-001', 'Dairy', 'Fresh Foods Suppliers', 220, 270),
  ('Mineral Water 1.5L', 'DEMO-WATER-001', 'Beverages', 'Al-Noor Distributors', 60, 80),
  ('Orange Juice 1L', 'DEMO-JUICE-001', 'Beverages', 'Al-Noor Distributors', 180, 220),
  ('Cold Drink 1.5L', 'DEMO-COLD-001', 'Beverages', 'Al-Noor Distributors', 100, 130),
  ('Chips Family Pack', 'DEMO-CHIPS-001', 'Snacks', 'Daily Needs Supply Co.', 50, 70),
  ('Chocolate Bar', 'DEMO-CHOC-001', 'Snacks', 'Daily Needs Supply Co.', 80, 110),
  ('Noodles Pack', 'DEMO-NOODLES-001', 'Snacks', 'Daily Needs Supply Co.', 45, 60),
  ('Bath Soap', 'DEMO-SOAP-001', 'Personal Care', 'Daily Needs Supply Co.', 90, 120),
  ('Shampoo 180ml', 'DEMO-SHAMPOO-001', 'Personal Care', 'Daily Needs Supply Co.', 250, 300),
  ('Toothpaste', 'DEMO-PASTE-001', 'Personal Care', 'Daily Needs Supply Co.', 130, 160),
  ('Dishwashing Liquid', 'DEMO-DISH-001', 'Household', 'City Wholesale Traders', 150, 190),
  ('Laundry Detergent 1kg', 'DEMO-DETERGENT-001', 'Household', 'City Wholesale Traders', 280, 330)
) AS v(name, sku, category_name, supplier_name, cost_price, sale_price)
JOIN categories c ON c.name = v.category_name
JOIN suppliers s ON s.name = v.supplier_name
WHERE NOT EXISTS (
  SELECT 1 FROM products p WHERE p.sku = v.sku
);

-- Create opening-stock rows only where no inventory row exists.
-- Existing Milk/Biscuits quantities are never overwritten. Tea receives a demo opening balance.
INSERT INTO inventory (product_id, quantity)
SELECT p.product_id,
       CASE WHEN p.sku = 'TEA-2026-001' THEN 25 ELSE 30 END
FROM products p
LEFT JOIN inventory i ON i.product_id = p.product_id
WHERE i.product_id IS NULL
  AND (
    p.sku LIKE 'DEMO-%'
    OR p.sku = 'TEA-2026-001'
  );

COMMIT;

-- Verification query
SELECT
  p.product_id, p.name, p.sku, c.name AS category,
  s.name AS supplier, COALESCE(i.quantity, 0) AS stock
FROM products p
LEFT JOIN categories c ON c.category_id = p.category_id
LEFT JOIN suppliers s ON s.supplier_id = p.supplier_id
LEFT JOIN inventory i ON i.product_id = p.product_id
ORDER BY p.product_id;
