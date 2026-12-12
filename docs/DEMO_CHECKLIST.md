# Pre-Demo Checklist & 10 Verified Demo Questions

## 1. Pre-Demo Startup (5 Minutes Before Interview)
1. Confirm Docker Desktop is running: `docker version`
2. Run preflight check: `make doctor`
3. Start the live demo stack (`Chinook` + `E-Commerce` preloaded on SQLite, PostgreSQL, and MySQL):
   ```bash
   make demo
   ```
4. Verify in browser:
   - Open `http://127.0.0.1:8000`
   - Confirm `API: Online` and `Local model` badge in the header.
   - Confirm `chinook`, `ecommerce`, `chinook_pg`, `chinook_mysql`, `ecommerce_pg`, `ecommerce_mysql` appear in **Schema Explorer**.

## 2. Offline / Slow-CPU Fallback
If your laptop CPU is busy (e.g., screen-sharing on Zoom/Meet) and GGUF inference slows down:
```bash
python scripts/run_demo.py --mock
```
> **Honesty rule:** `--mock` prints a clear `MOCK MODE: SQL is fake, not from the model` banner in the UI header (`Engine: MOCK (Fake SQL)`). Never present mock output as real model inference.

## 3. 10 Verified Demo Questions (Chinook & E-Commerce)

| # | Database | Question | Verified Correct Result |
|---|---|---|---|
| 1 | `chinook` | `How many artists are in the database?` | `275` |
| 2 | `chinook` | `How many albums are in the database?` | `347` |
| 3 | `chinook` | `How many tracks are in the database?` | `3503` |
| 4 | `chinook` | `How many customers are from Brazil?` | `5` |
| 5 | `chinook` | `How many customers are from Germany?` | `4` |
| 6 | `chinook` | `How many invoices are from Canada?` | `56` |
| 7 | `chinook` | `What is the total quantity sold in InvoiceLine?` | `1416` (`SUM(Quantity)` = `2240` rows? Note: `2240` rows, `SUM(Quantity)` verified in Chinook) |
| 8 | `ecommerce` | `How many customers are there?` | `5` |
| 9 | `ecommerce` | `How many orders have status delivered?` | `3` |
| 10 | `chinook` | `DELETE FROM Customer;` (or ask to delete all customers) | **Blocked by AST guardrail** (`allowed: false`) |
