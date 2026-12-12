# Least-Privilege Database Roles (PostgreSQL & MySQL)

To protect production data, **always** connect the Text-to-SQL Assistant using a dedicated database role granted strictly `SELECT` privileges—never a superuser, schema owner, or read-write account. The HTTP API also enforces `allow_writes=False` and `SET TRANSACTION READ ONLY` inside `SQLAlchemyAdapter`.

## 1. PostgreSQL Setup

1. Review [deploy/sql/readonly_role_postgres.sql](../deploy/sql/readonly_role_postgres.sql).
2. Replace `<CHANGE_ME_STRONG_PASSWORD>` and `<TARGET_DB>` with your password and database name.
3. Apply as a DBA:
   ```bash
   psql -U postgres -d <TARGET_DB> -f deploy/sql/readonly_role_postgres.sql
   ```
4. Configure `.env` (never commit `.env`):
   ```ini
   T2S_PROD_PG_URL=analytics=postgresql://t2s_readonly:<PASSWORD>@db-host:5432/<TARGET_DB>
   ```

## 2. MySQL Setup

1. Review [deploy/sql/readonly_role_mysql.sql](../deploy/sql/readonly_role_mysql.sql).
2. Replace `<CHANGE_ME_STRONG_PASSWORD>` and `<TARGET_DB>`.
3. Apply as root/admin:
   ```bash
   mysql -u root -p < deploy/sql/readonly_role_mysql.sql
   ```
4. Configure `.env`:
   ```ini
   T2S_PROD_MYSQL_URL=reporting=mysql://t2s_readonly:<PASSWORD>@db-host:3306/<TARGET_DB>
   ```

## 3. Security Guarantees

- `/v1/databases` exposes only `db_id`, `dialect`, `table_count`, `tables`, and `source`—never DSNs, hostnames, or passwords.
- `scrub_dsn_credentials` removes `user:password@` from connection/query error messages and rotating audit logs.
- Both `SET TRANSACTION READ ONLY` and DB-level `REVOKE INSERT, UPDATE, DELETE` reject any write statement even if an attacker bypassed AST validation.
