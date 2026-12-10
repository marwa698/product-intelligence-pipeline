-- seed_sources.sql : the default source (the whole books.toscrape.com catalogue).
-- Safe to re-run. More sources are added from the dashboard "Sources" page.
USE products_db;

INSERT INTO sources (name, start_url, category_name, config, max_products)
VALUES ('Books to Scrape (all books)',
        'https://books.toscrape.com/catalogue/page-1.html',
        NULL,
        '{"preset": "books_toscrape"}',
        1000)
ON DUPLICATE KEY UPDATE name = VALUES(name);
