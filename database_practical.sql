-- AgriConnect SQLite practical SQL (snapshot: 2026-11-30)
-- Run from the project SQLite database in a SQL client that supports SQLite.
-- Read queries target the real AgriConnect schema.
-- All INSERT/UPDATE/DELETE examples below target only a TEMP table and roll back.
-- Before adapting DML to persistent application tables, make a fresh verified copy:
-- PowerShell example (manual; not executed by this script):
-- Copy-Item .\db.sqlite3 .\db.sqlite3.pre-practical.bak

-- 1. SELECT: list marketplace products (3 rows in the current snapshot).
SELECT id, name, category, price, quantity, location
FROM agriapp_product;

-- 2. WHERE: filter by a condition (3 rows where price >= 0 in this snapshot).
SELECT id, name, price
FROM agriapp_product
WHERE price >= 0;

-- 3. ORDER BY: highest price first (3 rows).
SELECT id, name, price
FROM agriapp_product
ORDER BY price DESC, id;

-- 4. DISTINCT: list categories (3 rows in this snapshot).
SELECT DISTINCT category
FROM agriapp_product
ORDER BY category;
-- Expected category values: Fruit/vegetable, Fruits, fruits.

-- 5. Aggregate functions: one summary row.
SELECT COUNT(*) AS product_count,
       MIN(price) AS min_price,
       MAX(price) AS max_price,
       ROUND(AVG(price), 2) AS average_price,
       SUM(quantity) AS total_quantity
FROM agriapp_product;
-- Expected: 3 | 110 | 120 | 113.33 | 770

-- 6. GROUP BY: one row per category (3 rows, one product each).
SELECT category, COUNT(*) AS product_count
FROM agriapp_product
GROUP BY category
ORDER BY category;

-- 7. HAVING: filter grouped results (3 categories in this snapshot).
SELECT category, COUNT(*) AS product_count
FROM agriapp_product
GROUP BY category
HAVING COUNT(*) >= 1
ORDER BY category;

-- 8. INNER JOIN: product and its owner (3 rows).
SELECT p.id AS product_id, u.id AS owner_id
FROM agriapp_product AS p
INNER JOIN auth_user AS u ON u.id = p.owner_id
ORDER BY p.id;

-- 9. Three-table JOIN: product, owner and owner profile (3 rows).
SELECT p.id AS product_id, u.id AS owner_id, pr.role
FROM agriapp_product AS p
INNER JOIN auth_user AS u ON u.id = p.owner_id
INNER JOIN agriapp_profile AS pr ON pr.user_id = u.id
ORDER BY p.id;

-- 10. LEFT JOIN: retain all products, including those without reviews (3 rows;
-- review_count is 0 for each product in the current snapshot).
SELECT p.id AS product_id, COUNT(r.id) AS review_count
FROM agriapp_product AS p
LEFT JOIN agriapp_productreview AS r ON r.product_id = p.id
GROUP BY p.id
ORDER BY p.id;

-- 11. Subquery: products priced above the overall average (1 row currently).
SELECT id, name, price
FROM agriapp_product
WHERE price > (SELECT AVG(price) FROM agriapp_product)
ORDER BY price DESC;

-- 12-14. Safe INSERT, UPDATE and DELETE demonstrations.
-- The TEMP table disappears when this savepoint is rolled back/released.
SAVEPOINT practical_demo;
CREATE TEMP TABLE practical_demo_product (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    price NUMERIC NOT NULL CHECK (price >= 0),
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    location TEXT NOT NULL
);

-- INSERT (one temporary sample row).
INSERT INTO practical_demo_product (id, name, category, price, quantity, location)
VALUES (1, 'Demo Tomatoes', 'Demo Produce', 25, 2, 'Demo Farm');
SELECT COUNT(*) AS inserted_rows FROM practical_demo_product;
-- Expected: 1

-- UPDATE (only the temporary sample row).
UPDATE practical_demo_product SET price = 30 WHERE id = 1;
SELECT price AS updated_price FROM practical_demo_product WHERE id = 1;
-- Expected: 30

-- DELETE (only the temporary sample row).
DELETE FROM practical_demo_product WHERE id = 1;
SELECT COUNT(*) AS remaining_rows FROM practical_demo_product;
-- Expected: 0

-- Undo the temporary demonstration schema and data.
ROLLBACK TO practical_demo;
RELEASE practical_demo;