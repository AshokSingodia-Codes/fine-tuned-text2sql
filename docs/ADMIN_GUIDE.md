# Administrator Guide

## 1. Initial Setup & Key Generation
```bash
git clone https://github.com/AshokSingodia-Codes/fine-tuned-text2sql.git
cd fine-tuned-text2sql
./scripts/bootstrap.sh   # Windows: .\scripts\bootstrap.ps1
make prod-up             # HTTPS on https://localhost
```
Save `API_KEY`, `ADMIN_API_KEY`, and `CONNECTION_ENC_KEY` from the bootstrap output.

## 2. Creating Least-Privilege Database Users
Use the Workbench **Generate Safe Read-Only User SQL** button or apply `deploy/sql/readonly_role_postgres.sql` / `deploy/sql/readonly_role_mysql.sql`. See [`docs/DB_ROLES.md`](DB_ROLES.md).

## 3. Operational Commands
- **Preflight check:** `make doctor`
- **Backup audit DB + connections:** `make backup` (`python scripts/backup_restore.py backup`)
- **Restore backup:** `make restore ARCHIVE=reports/backups/t2s_backup_<TS>.tar.gz`
- **Rotate `CONNECTION_ENC_KEY`:** `python scripts/rotate_connection_key.py --old-key "$OLD_KEY"`
- **Smoke test live prod stack:** `make prod-test` (`bash scripts/smoke_prod.sh`)
- **Upgrade:** `make backup && git pull && make prod-up && make doctor && make prod-test`
