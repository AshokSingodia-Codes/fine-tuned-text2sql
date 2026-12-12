"""Dialect SQL transpilation (SQLite -> PostgreSQL/MySQL) and dialect-aware AST validation."""

import re
from typing import Dict, Optional, Set

import sqlglot
from sqlglot import exp
from sqlglot.tokens import TokenType

from t2s.db.adapters.base import SchemaModel
from t2s.safety.policy import SafetyPolicy
from t2s.safety.validator import ValidationVerdict

DIALECT_ALLOWED_FUNCTIONS: Dict[str, Set[str]] = {
    "postgres": {
        "to_char",
        "date_trunc",
        "extract",
        "ilike",
        "concat",
        "char_length",
        "position",
        "split_part",
        "age",
        "now",
        "current_date",
        "cast",
    },
    "mysql": {
        "date_format",
        "year",
        "month",
        "day",
        "concat",
        "char_length",
        "ifnull",
        "locate",
        "now",
        "curdate",
        "cast",
    },
}

DIALECT_DENIED_FUNCTIONS: Dict[str, Set[str]] = {
    "postgres": {
        "pg_sleep",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_stat_file",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "dblink",
        "lo_import",
        "lo_export",
    },
    "mysql": {
        "sleep",
        "benchmark",
        "load_file",
        "sys_exec",
        "sys_eval",
        "get_lock",
    },
}


def _restore_schema_casing_and_quote(
    parsed: exp.Expression, schema: Optional[SchemaModel]
) -> exp.Expression:
    """Map case-folded identifiers back to exact schema casing and quote mixed-case names."""
    if schema is None:
        return parsed

    table_case = {t.name.lower(): t.name for t in schema.tables}
    col_case: Dict[str, str] = {}
    for t in schema.tables:
        for c in t.columns:
            col_case.setdefault(c.name.lower(), c.name)

    for tbl in parsed.find_all(exp.Table):
        if tbl.this and isinstance(tbl.this, exp.Identifier):
            orig = table_case.get(tbl.name.lower())
            if orig:
                tbl.set("this", exp.to_identifier(orig, quoted=True))

    aliases = {a.alias.lower() for a in parsed.find_all(exp.Alias) if a.alias}
    for col in list(parsed.find_all(exp.Column)):
        if col.this and isinstance(col.this, exp.Identifier):
            orig = col_case.get(col.name.lower())
            if orig:
                col.set("this", exp.to_identifier(orig, quoted=True))
            elif col.this.quoted and not col.table and col.name.lower() not in aliases:
                # SQLite accepts double-quoted string literals ("Brazil"); convert to 'Brazil' for PG/MySQL
                col.replace(exp.Literal.string(col.name))

    return parsed


def transpile_sqlite_to_dialect(
    sql: str,
    target_dialect: str,
    schema: Optional[SchemaModel] = None,
) -> str:
    """Transpile SQLite-flavored SQL into target dialect ('sqlite', 'postgres', 'mysql')."""
    clean = (sql or "").strip().rstrip(";")
    if not clean:
        return ""
    if target_dialect == "sqlite":
        return sql if sql.strip().endswith(";") else f"{clean};"

    parsed = sqlglot.parse_one(clean, read="sqlite")
    parsed = _restore_schema_casing_and_quote(parsed, schema)
    out_sql = parsed.sql(dialect=target_dialect, identify=True)
    return out_sql if out_sql.endswith(";") else f"{out_sql};"


def validate_sql_for_dialect(
    sql: str,
    dialect: str = "sqlite",
    policy: Optional[SafetyPolicy] = None,
) -> ValidationVerdict:
    """Validate SQL for PostgreSQL or MySQL with dialect-aware AST parsing & function rules."""
    if dialect == "sqlite":
        from t2s.safety.validator import SQLValidator

        return SQLValidator(policy).validate(sql)

    active_policy = policy or SafetyPolicy.load()
    raw = (sql or "").strip()
    if not raw:
        return ValidationVerdict(allowed=False, reasons=["Empty SQL query"], rewritten_sql="")
    if len(raw) > active_policy.max_query_length:
        return ValidationVerdict(
            allowed=False,
            reasons=[f"SQL exceeds max length ({active_policy.max_query_length})"],
            rewritten_sql="",
        )

    reasons: list[str] = []
    try:
        for tok in sqlglot.tokenize(raw, read=dialect):
            if (
                tok.comments
                or tok.token_type in (TokenType.COMMENT, TokenType.HINT)
                or "COMMENT" in tok.token_type.name
            ):
                reasons.append("SQL comments are not allowed")
                break
    except Exception:
        if "--" in raw or "/*" in raw:
            reasons.append("SQL comments are not allowed")

    clean_stmt = raw.rstrip(";").strip()
    try:
        stmts = [s for s in sqlglot.parse(clean_stmt, read=dialect) if s is not None]
        if len(stmts) > 1:
            reasons.append("Multiple SQL statements are strictly forbidden")
    except Exception as exc:
        return ValidationVerdict(allowed=False, reasons=[f"SQL parsing error: {exc}"])

    if not stmts:
        return ValidationVerdict(allowed=False, reasons=["Invalid SQL AST"])
    parsed = stmts[0]

    if not isinstance(parsed, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        reasons.append(f"Root query type '{parsed.key}' is not allowed (SELECT only)")

    for expr in parsed.find_all(
        (
            exp.Drop,
            exp.Delete,
            exp.Insert,
            exp.Update,
            exp.Alter,
            exp.Create,
            exp.Command,
            exp.Pragma,
        )
    ):
        reasons.append(f"Forbidden statement/keyword detected: {expr.key.upper()}")

    for tbl in parsed.find_all(exp.Table):
        t_low = tbl.name.lower()
        if t_low in active_policy.denied_tables or t_low.startswith("pg_"):
            reasons.append(f"Access to denied system table '{tbl.name}' is blocked")

    for col in parsed.find_all(exp.Column):
        c_low = col.name.lower()
        for dc in active_policy.denied_columns:
            if c_low == dc or c_low.startswith(f"{dc}_") or c_low.endswith(f"_{dc}"):
                reasons.append(f"Access to denied sensitive column '{col.name}' is blocked")

    allowed_funcs = {
        f.lower() for f in active_policy.allowed_functions
    } | DIALECT_ALLOWED_FUNCTIONS.get(dialect, set())
    denied_funcs = {
        f.lower() for f in active_policy.denied_functions
    } | DIALECT_DENIED_FUNCTIONS.get(dialect, set())

    # Also allow common sqlglot normalized AST keys for aggregate/window/cast nodes
    allowed_ast_func_keys = allowed_funcs | {
        "cast",
        "anonymous",
        "distinct",
        "tsordstotimestamp",
        "timetostr",
        "rownumber",
        "denserank",
        "ilike",
        "exists",
    }

    for node in parsed.find_all(exp.Expression):
        if isinstance(node, (exp.Anonymous, exp.Func)) and not isinstance(
            node, (exp.And, exp.Or, exp.Not, exp.Binary, exp.Connector, exp.Case, exp.If)
        ):
            if isinstance(node, exp.Anonymous):
                f_name = (
                    node.this.name.lower() if hasattr(node.this, "name") else str(node.this).lower()
                )
            else:
                f_name = node.key.lower()
            if f_name in denied_funcs:
                reasons.append(f"Execution of function '{f_name}' is denied by policy")
            elif f_name not in allowed_ast_func_keys:
                reasons.append(f"Function '{f_name}' is not in the allowed functions policy")

    for df in denied_funcs:
        if re.search(r"\b" + re.escape(df) + r"\s*\(", clean_stmt, re.IGNORECASE):
            msg = f"Execution of function '{df}' is denied by policy"
            if msg not in reasons:
                reasons.append(msg)

    rewritten_sql = clean_stmt
    if isinstance(parsed, exp.Select):
        limit_exp = parsed.args.get("limit")
        if limit_exp is None:
            parsed = parsed.limit(active_policy.max_row_limit)
        else:
            try:
                curr = int(limit_exp.expression.this)
                if curr > active_policy.max_row_limit:
                    parsed = parsed.limit(active_policy.max_row_limit)
            except Exception:
                parsed = parsed.limit(active_policy.max_row_limit)
        rewritten_sql = parsed.sql(dialect=dialect)

    if not rewritten_sql.endswith(";"):
        rewritten_sql += ";"

    return ValidationVerdict(
        allowed=len(reasons) == 0,
        reasons=list(dict.fromkeys(reasons)),
        rewritten_sql=rewritten_sql if not reasons else "",
    )
