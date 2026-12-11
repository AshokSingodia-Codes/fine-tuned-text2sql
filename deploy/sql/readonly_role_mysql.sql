-- Least-privilege read-only MySQL role template for Text-to-SQL Assistant.
-- Replace <CHANGE_ME_STRONG_PASSWORD> and <TARGET_DB> before running.
-- Never commit real passwords to version control.

CREATE USER IF NOT EXISTS 't2s_readonly'@'%' IDENTIFIED BY '<CHANGE_ME_STRONG_PASSWORD>';

-- Start from zero privileges and explicitly grant strictly SELECT
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 't2s_readonly'@'%';
GRANT SELECT ON <TARGET_DB>.* TO 't2s_readonly'@'%';

-- Enforce resource limits on the read-only account
ALTER USER 't2s_readonly'@'%' WITH MAX_QUERIES_PER_HOUR 3600 MAX_USER_CONNECTIONS 10;

FLUSH PRIVILEGES;
