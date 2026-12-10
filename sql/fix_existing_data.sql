-- fix_existing_data.sql : ONE-TIME clean-up of data that was loaded before the cleaning fix.
-- Run it on the live warehouse, AFTER taking a backup (see the command in step 0).
USE products_db;

-- 0) BACKUP (run in the VM shell, not in mysql):
--    docker exec warehouse-db mysqldump -uroot -p products_db > ~/backup_$(date +%F).sql

-- 1) Category "Tvs" was written by the old title-casing; the correct spelling is "TVs".
--    (products.category is also corrected by the next scrape, but old daily snapshots keep the old text.)
UPDATE price_history SET category = 'TVs' WHERE category = 'Tvs';
UPDATE products      SET category = 'TVs' WHERE category = 'Tvs';

-- 2) Product names are repaired by the next scrape (the upsert rewrites product_name), so no SQL is needed.
--    Check after "Scrape now":   SELECT product_name FROM products WHERE source_id = 4;

-- 3) OPTIONAL and IRREVERSIBLE - only after you added the Egyptian (EGP) sources.
--    Removes the demo "Books to Scrape" source (prices in GBP) and ALL its products and price history,
--    so the warehouse has one currency. Remove the leading "-- " of the 4 statements to run them.
-- DELETE ph FROM price_history ph JOIN products p ON p.product_id = ph.product_id
--   WHERE p.source_id = (SELECT source_id FROM sources WHERE name LIKE 'Books to Scrape%');
-- DELETE FROM products WHERE source_id = (SELECT source_id FROM sources WHERE name LIKE 'Books to Scrape%');
-- DELETE FROM sources  WHERE name LIKE 'Books to Scrape%';
-- SELECT currency, COUNT(*) FROM price_history GROUP BY currency;      -- must show EGP only

-- 4) Checks
SELECT category, COUNT(*) FROM products GROUP BY category ORDER BY 2 DESC;
SELECT currency, COUNT(*) FROM price_history GROUP BY currency;
