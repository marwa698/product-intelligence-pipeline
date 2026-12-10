-- remove_books_gbp.sql : ONE-TIME. Removes the demo "Books to Scrape" source (prices in GBP) and ALL of its
-- products and price history, so the warehouse holds only Egyptian-pound (EGP) data.
-- IRREVERSIBLE. Do it only AFTER (1) a backup and (2) the EGP sources have been added and scraped once.
--   backup (VM shell):  docker exec warehouse-db mysqldump -uroot -p"$P" products_db > ~/backup_$(date +%F).sql
--   run    (VM shell):  docker exec -i warehouse-db mysql -uroot -p"$P" products_db < sql/remove_books_gbp.sql
USE products_db;

-- before
SELECT s.name, ph.currency, COUNT(*) AS price_rows
FROM price_history ph JOIN products p ON p.product_id = ph.product_id
LEFT JOIN sources s ON s.source_id = p.source_id GROUP BY s.name, ph.currency;

DELETE ph FROM price_history ph JOIN products p ON p.product_id = ph.product_id
  WHERE p.source_id IN (SELECT source_id FROM sources WHERE name LIKE 'Books to Scrape%');
DELETE FROM products WHERE source_id IN (SELECT source_id FROM sources WHERE name LIKE 'Books to Scrape%');
DELETE FROM sources  WHERE name LIKE 'Books to Scrape%';

-- after: must show EGP only
SELECT currency, COUNT(*) AS price_rows FROM price_history GROUP BY currency;
SELECT category, COUNT(*) AS products FROM products GROUP BY category ORDER BY 2 DESC;
