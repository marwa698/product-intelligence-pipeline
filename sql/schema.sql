-- =====================================================
-- schema.sql : Web-to-Warehouse Product Intelligence Pipeline
-- Database : MySQL 8.0+
-- Owner : Member 2 (Gany Mohamed)
-- =====================================================

CREATE DATABASE IF NOT EXISTS products_db
CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

USE products_db;

-- 1) Staging: today's incoming data (emptied on every run)
DROP TABLE IF EXISTS stg_products;
CREATE TABLE stg_products (
    product_name VARCHAR(500),
    category VARCHAR(100),
    price DECIMAL(10,2),
    currency VARCHAR(3),
    rating INT,
    availability VARCHAR(50),
    product_url VARCHAR(500),
    scraped_at DATETIME
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 2) Sources: websites/categories to scrape every day (managed from the dashboard "Sources" page)
CREATE TABLE IF NOT EXISTS sources (
    source_id     INT AUTO_INCREMENT PRIMARY KEY,
    name          VARCHAR(100)  NOT NULL,
    start_url     VARCHAR(1000) NOT NULL,       -- listing / category page where scraping starts
    category_name VARCHAR(100),                 -- label used when the page itself has no category
    config        JSON,                         -- {"preset": ..., "selectors": {...}, "default_currency": ..., "max_pages": ...}
    max_products  INT NOT NULL DEFAULT 100,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_run_at   DATETIME,
    last_status   VARCHAR(20),                  -- 'success' or 'failed'
    last_error    TEXT,
    UNIQUE KEY uq_source_url (start_url(255)),
    CONSTRAINT chk_max_products CHECK (max_products BETWEEN 1 AND 5000)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 3) Products: one row per product (current state)
CREATE TABLE IF NOT EXISTS products (
    product_id INT AUTO_INCREMENT PRIMARY KEY,
    product_url VARCHAR(500) NOT NULL UNIQUE,
    product_name VARCHAR(500) NOT NULL,
    category VARCHAR(100),
    first_seen DATE NOT NULL,
    last_seen DATE NOT NULL,
    is_active BOOLEAN DEFAULT TRUE,
    source_id INT NULL,                          -- which source the product came from (NULL = legacy rows)
    INDEX idx_products_category (category),
    INDEX idx_products_source (source_id),
    CONSTRAINT fk_products_source FOREIGN KEY (source_id) REFERENCES sources(source_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 4) Price history: one row per product per day (snapshot)
CREATE TABLE IF NOT EXISTS price_history (
    history_id INT AUTO_INCREMENT PRIMARY KEY,
    product_id INT NOT NULL,
    price DECIMAL(10,2) NOT NULL,
    currency VARCHAR(3) DEFAULT 'GBP',
    rating INT,
    availability VARCHAR(50),
    category VARCHAR(100),
    scraped_at DATETIME NOT NULL,
    snapshot_date DATE NOT NULL,
    UNIQUE KEY uq_product_day (product_id, snapshot_date), -- same product cannot appear twice on the same day
    INDEX idx_history_snapshot (snapshot_date),
    CONSTRAINT fk_history_product FOREIGN KEY (product_id) REFERENCES products(product_id),
    CONSTRAINT chk_price CHECK (price > 0),
    CONSTRAINT chk_rating CHECK (rating BETWEEN 1 AND 5)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 5) Internal catalog: the company's own list, used for comparison
CREATE TABLE IF NOT EXISTS internal_catalog (
    catalog_id INT AUTO_INCREMENT PRIMARY KEY,
    product_name VARCHAR(500) NOT NULL,
    category VARCHAR(100),
    internal_price DECIMAL(10,2)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 6) Quality log: results of data-quality checks
CREATE TABLE IF NOT EXISTS etl_quality_log (
    log_id INT AUTO_INCREMENT PRIMARY KEY,
    run_date DATE,
    check_name VARCHAR(100),
    status VARCHAR(10),        -- 'PASS', 'WARN' or 'FAIL'
    details TEXT,
    source_id INT NULL,        -- which source the check was run for
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 7) Pipeline run log: one row per Airflow DAG run (feeds the Pipeline Health page)
CREATE TABLE IF NOT EXISTS pipeline_run_log (
    run_id        INT AUTO_INCREMENT PRIMARY KEY,
    dag_run_id    VARCHAR(250) NOT NULL,
    start_time    DATETIME,
    end_time      DATETIME,
    duration_sec  INT,
    status        VARCHAR(20),          -- 'success', 'partial' (some source failed) or 'failed'
    failed_task   VARCHAR(100),         -- NULL when the run succeeded
    rows_scraped  INT,
    rows_loaded   INT,
    rows_rejected INT,
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_dag_run (dag_run_id),
    INDEX idx_run_start (start_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
