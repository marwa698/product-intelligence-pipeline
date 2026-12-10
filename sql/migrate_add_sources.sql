-- migrate_add_sources.sql : upgrade an EXISTING database (created before the multi-source feature).
-- Fresh databases do NOT need this file (schema.sql already has everything).
-- Safe to run more than once. After it, re-run sql/views.sql.
--   docker compose exec -T warehouse-db mysql -uroot -p"$DB_ROOT_PASSWORD" products_db < sql/migrate_add_sources.sql
--   docker compose exec -T warehouse-db mysql -uroot -p"$DB_ROOT_PASSWORD" products_db < sql/views.sql
USE products_db;

CREATE TABLE IF NOT EXISTS sources (
    source_id     INT AUTO_INCREMENT PRIMARY KEY,
    name          VARCHAR(100)  NOT NULL,
    start_url     VARCHAR(1000) NOT NULL,
    category_name VARCHAR(100),
    config        JSON,
    max_products  INT NOT NULL DEFAULT 100,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_run_at   DATETIME,
    last_status   VARCHAR(20),
    last_error    TEXT,
    UNIQUE KEY uq_source_url (start_url(255)),
    CONSTRAINT chk_max_products CHECK (max_products BETWEEN 1 AND 5000)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- products.source_id (+ index + foreign key), only if missing
SET @has := (SELECT COUNT(*) FROM information_schema.columns
             WHERE table_schema = DATABASE() AND table_name = 'products' AND column_name = 'source_id');
SET @sql := IF(@has = 0,
    'ALTER TABLE products ADD COLUMN source_id INT NULL, ADD INDEX idx_products_source (source_id), ADD CONSTRAINT fk_products_source FOREIGN KEY (source_id) REFERENCES sources(source_id) ON DELETE SET NULL',
    'SELECT 1');
PREPARE s FROM @sql; EXECUTE s; DEALLOCATE PREPARE s;

-- etl_quality_log.source_id, only if missing
SET @has := (SELECT COUNT(*) FROM information_schema.columns
             WHERE table_schema = DATABASE() AND table_name = 'etl_quality_log' AND column_name = 'source_id');
SET @sql := IF(@has = 0, 'ALTER TABLE etl_quality_log ADD COLUMN source_id INT NULL', 'SELECT 1');
PREPARE s FROM @sql; EXECUTE s; DEALLOCATE PREPARE s;

-- default source + attach the existing products to it
INSERT INTO sources (name, start_url, category_name, config, max_products)
VALUES ('Books to Scrape (all books)', 'https://books.toscrape.com/catalogue/page-1.html', NULL,
        '{"preset": "books_toscrape"}', 1000)
ON DUPLICATE KEY UPDATE name = VALUES(name);

UPDATE products
   SET source_id = (SELECT source_id FROM sources WHERE start_url = 'https://books.toscrape.com/catalogue/page-1.html')
 WHERE source_id IS NULL;
