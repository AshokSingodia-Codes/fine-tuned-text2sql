"""Create db/seeds/ecommerce.sqlite and tests/data/multidb_business_20.json for multi-DB evals."""

import json
import sqlite3
from pathlib import Path


def create_ecommerce_db(db_path: Path = Path("db/seeds/ecommerce.sqlite")) -> None:
    """Create and seed a realistic 5-table e-commerce SQLite database."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE categories (
                category_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL
            );
            CREATE TABLE customers (
                customer_id INTEGER PRIMARY KEY,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL,
                country TEXT NOT NULL,
                signup_year INTEGER NOT NULL
            );
            CREATE TABLE products (
                product_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                category_id INTEGER NOT NULL,
                unit_price REAL NOT NULL,
                stock_qty INTEGER NOT NULL,
                FOREIGN KEY (category_id) REFERENCES categories(category_id)
            );
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL,
                order_date TEXT NOT NULL,
                status TEXT NOT NULL,
                total_amount REAL NOT NULL,
                FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
            );
            CREATE TABLE order_items (
                item_id INTEGER PRIMARY KEY,
                order_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                quantity INTEGER NOT NULL,
                unit_price REAL NOT NULL,
                FOREIGN KEY (order_id) REFERENCES orders(order_id),
                FOREIGN KEY (product_id) REFERENCES products(product_id)
            );
            INSERT INTO categories VALUES (1, 'Electronics'), (2, 'Books'), (3, 'Home');
            INSERT INTO customers VALUES
                (1, 'Alice Meyer', 'alice@example.com', 'Germany', 2023),
                (2, 'Bob Silva', 'bob@example.com', 'Brazil', 2024),
                (3, 'Clara Chen', 'clara@example.com', 'USA', 2022),
                (4, 'David Patel', 'david@example.com', 'India', 2024),
                (5, 'Eva Novak', 'eva@example.com', 'Germany', 2023);
            INSERT INTO products VALUES
                (1, 'Wireless Mouse', 1, 29.99, 120),
                (2, 'Mechanical Keyboard', 1, 89.50, 45),
                (3, 'SQL Cookbook', 2, 39.00, 80),
                (4, 'Desk Lamp', 3, 24.00, 60),
                (5, 'USB-C Hub', 1, 49.00, 35);
            INSERT INTO orders VALUES
                (101, 1, '2024-01-15', 'shipped', 119.49),
                (102, 2, '2024-02-10', 'delivered', 39.00),
                (103, 1, '2024-03-05', 'delivered', 49.00),
                (104, 3, '2024-03-18', 'cancelled', 24.00),
                (105, 4, '2024-04-02', 'delivered', 138.50),
                (106, 5, '2024-04-12', 'shipped', 29.99);
            INSERT INTO order_items VALUES
                (1, 101, 1, 1, 29.99),
                (2, 101, 2, 1, 89.50),
                (3, 102, 3, 1, 39.00),
                (4, 103, 5, 1, 49.00),
                (5, 104, 4, 1, 24.00),
                (6, 105, 2, 1, 89.50),
                (7, 105, 5, 1, 49.00),
                (8, 106, 1, 1, 29.99);
            """
        )
        conn.commit()
    finally:
        conn.close()


BUSINESS_QUESTIONS = [
    {
        "id": "BIZ_01",
        "question": "How many customers are there?",
        "gold_sql": "SELECT COUNT(*) FROM customers;",
    },
    {
        "id": "BIZ_02",
        "question": "How many orders have status delivered?",
        "gold_sql": "SELECT COUNT(*) FROM orders WHERE status = 'delivered';",
    },
    {
        "id": "BIZ_03",
        "question": "List the names of customers from Germany.",
        "gold_sql": "SELECT full_name FROM customers WHERE country = 'Germany';",
    },
    {
        "id": "BIZ_04",
        "question": "What is the total revenue across all orders?",
        "gold_sql": "SELECT SUM(total_amount) FROM orders;",
    },
    {
        "id": "BIZ_05",
        "question": "Find the most expensive product name and price.",
        "gold_sql": "SELECT name, unit_price FROM products ORDER BY unit_price DESC LIMIT 1;",
    },
    {
        "id": "BIZ_06",
        "question": "How many products are in each category?",
        "gold_sql": "SELECT c.name, COUNT(*) FROM categories c JOIN products p ON c.category_id = p.category_id GROUP BY c.category_id, c.name;",
    },
    {
        "id": "BIZ_07",
        "question": "What is the average order total amount?",
        "gold_sql": "SELECT AVG(total_amount) FROM orders;",
    },
    {
        "id": "BIZ_08",
        "question": "Count customers by country.",
        "gold_sql": "SELECT country, COUNT(*) FROM customers GROUP BY country;",
    },
    {
        "id": "BIZ_09",
        "question": "List all products in the Electronics category.",
        "gold_sql": "SELECT p.name FROM products p JOIN categories c ON p.category_id = c.category_id WHERE c.name = 'Electronics';",
    },
    {
        "id": "BIZ_10",
        "question": "Which customer placed the highest total value of orders?",
        "gold_sql": "SELECT c.full_name, SUM(o.total_amount) AS spent FROM customers c JOIN orders o ON c.customer_id = o.customer_id GROUP BY c.customer_id, c.full_name ORDER BY spent DESC LIMIT 1;",
    },
    {
        "id": "BIZ_11",
        "question": "How many orders were placed in 2024?",
        "gold_sql": "SELECT COUNT(*) FROM orders WHERE order_date LIKE '2024%';",
    },
    {
        "id": "BIZ_12",
        "question": "List products with stock quantity below 50.",
        "gold_sql": "SELECT name, stock_qty FROM products WHERE stock_qty < 50;",
    },
    {
        "id": "BIZ_13",
        "question": "What is the total quantity sold for each product?",
        "gold_sql": "SELECT p.name, SUM(oi.quantity) FROM products p JOIN order_items oi ON p.product_id = oi.product_id GROUP BY p.product_id, p.name;",
    },
    {
        "id": "BIZ_14",
        "question": "Show order ids and statuses for Alice Meyer.",
        "gold_sql": "SELECT o.order_id, o.status FROM orders o JOIN customers c ON o.customer_id = c.customer_id WHERE c.full_name = 'Alice Meyer';",
    },
    {
        "id": "BIZ_15",
        "question": "How many orders are cancelled?",
        "gold_sql": "SELECT COUNT(*) FROM orders WHERE status = 'cancelled';",
    },
    {
        "id": "BIZ_16",
        "question": "List customers who signed up in 2023.",
        "gold_sql": "SELECT full_name FROM customers WHERE signup_year = 2023;",
    },
    {
        "id": "BIZ_17",
        "question": "What is the total stock quantity across all products?",
        "gold_sql": "SELECT SUM(stock_qty) FROM products;",
    },
    {
        "id": "BIZ_18",
        "question": "Find the top 3 products by unit price.",
        "gold_sql": "SELECT name, unit_price FROM products ORDER BY unit_price DESC LIMIT 3;",
    },
    {
        "id": "BIZ_19",
        "question": "How many distinct countries do customers come from?",
        "gold_sql": "SELECT COUNT(DISTINCT country) FROM customers;",
    },
    {
        "id": "BIZ_20",
        "question": "Show total order amount grouped by order status.",
        "gold_sql": "SELECT status, SUM(total_amount) FROM orders GROUP BY status;",
    },
]


if __name__ == "__main__":
    create_ecommerce_db()
    out = Path("tests/data/multidb_business_20.json")
    out.write_text(json.dumps(BUSINESS_QUESTIONS, indent=2), encoding="utf-8")
    print(f"Created db/seeds/ecommerce.sqlite and {out} ({len(BUSINESS_QUESTIONS)} questions).")
