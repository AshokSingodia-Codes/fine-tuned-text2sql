"""Parameterized SQL statement builder and defense-in-depth DML validator."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import sqlglot
from sqlglot import exp

from t2s.safety.policy import SafetyPolicy
from t2s.write.intent import TableSchema


class WriteValidationError(ValueError):
    """Raised when a planned or candidate write SQL statement fails safety checks."""


@dataclass
class WritePlan:
    """Structured modification plan built prior to SQL generation."""

    operation: str  # "INSERT" | "UPDATE" | "DELETE"
    table: str
    values: Dict[str, Any] = field(default_factory=dict)  # For INSERT
    set_values: Dict[str, Any] = field(default_factory=dict)  # For UPDATE
    where_pk_col: Optional[str] = None
    where_pk_values: List[Any] = field(default_factory=list)
    allow_unfiltered: bool = False


def _quote_ident(name: str, dialect: str = "sqlite") -> str:
    if dialect == "mysql":
        return "`" + name.replace("`", "``") + "`"
    return '"' + name.replace('"', '""') + '"'


def build_parameterized_sql(
    plan: WritePlan,
    schema: Dict[str, TableSchema],
    dialect: str = "sqlite",
    placeholder_style: str = "qmark",
) -> Tuple[str, Sequence[Any]]:
    """Build strictly parameterized DML from a structured WritePlan."""
    op = plan.operation.upper()
    if op not in ("INSERT", "UPDATE", "DELETE"):
        raise WriteValidationError(f"Unsupported write operation: {plan.operation}")

    if plan.table not in schema:
        raise WriteValidationError(f"Table '{plan.table}' does not exist in schema.")
    t_schema = schema[plan.table]
    valid_cols = set(t_schema.column_names)
    q_table = _quote_ident(plan.table, dialect=dialect)

    def _ph(idx: int) -> str:
        return "?" if placeholder_style == "qmark" else f":p{idx}"

    params_list: List[Any] = []
    params_dict: Dict[str, Any] = {}

    def _add_param(val: Any) -> str:
        idx = len(params_list)
        params_list.append(val)
        params_dict[f"p{idx}"] = val
        return _ph(idx)

    if op == "INSERT":
        if not plan.values:
            raise WriteValidationError("INSERT plan has no column values.")
        for col in plan.values:
            if col not in valid_cols:
                raise WriteValidationError(
                    f"Column '{col}' does not exist on table '{plan.table}'."
                )
        cols = list(plan.values.keys())
        cols_sql = ", ".join(_quote_ident(c, dialect=dialect) for c in cols)
        phs = ", ".join(_add_param(plan.values[c]) for c in cols)
        sql = f"INSERT INTO {q_table} ({cols_sql}) VALUES ({phs});"
        return sql, (params_dict if placeholder_style == "named" else params_list)

    if op == "UPDATE":
        if not plan.set_values:
            raise WriteValidationError("UPDATE plan requires at least one column assignment.")
        for col in plan.set_values:
            if col not in valid_cols:
                raise WriteValidationError(
                    f"Column '{col}' does not exist on table '{plan.table}'."
                )
        set_clauses = [
            f"{_quote_ident(col, dialect=dialect)} = {_add_param(val)}"
            for col, val in plan.set_values.items()
        ]
        sql = f"UPDATE {q_table} SET {', '.join(set_clauses)}"
        if not plan.allow_unfiltered:
            if not plan.where_pk_col or not plan.where_pk_values:
                raise WriteValidationError(
                    "Refusing UPDATE without confirmed primary-key WHERE target rows."
                )
            if plan.where_pk_col != "rowid" and plan.where_pk_col not in valid_cols:
                raise WriteValidationError(
                    f"WHERE column '{plan.where_pk_col}' does not exist on '{plan.table}'."
                )
            pk_ident = _quote_ident(plan.where_pk_col, dialect=dialect)
            in_phs = ", ".join(_add_param(v) for v in plan.where_pk_values)
            sql += f" WHERE {pk_ident} IN ({in_phs})"
        sql += ";"
        return sql, (params_dict if placeholder_style == "named" else params_list)

    # DELETE
    sql = f"DELETE FROM {q_table}"
    if not plan.allow_unfiltered:
        if not plan.where_pk_col or not plan.where_pk_values:
            raise WriteValidationError(
                "Refusing DELETE without confirmed primary-key WHERE target rows."
            )
        if plan.where_pk_col != "rowid" and plan.where_pk_col not in valid_cols:
            raise WriteValidationError(
                f"WHERE column '{plan.where_pk_col}' does not exist on '{plan.table}'."
            )
        pk_ident = _quote_ident(plan.where_pk_col, dialect=dialect)
        in_phs = ", ".join(_add_param(v) for v in plan.where_pk_values)
        sql += f" WHERE {pk_ident} IN ({in_phs})"
    sql += ";"
    return sql, (params_dict if placeholder_style == "named" else params_list)


def validate_write_sql(
    sql: str,
    expected_operation: str,
    schema: Dict[str, TableSchema],
    policy: Optional[SafetyPolicy] = None,
    allow_unfiltered: bool = False,
    dialect: str = "sqlite",
) -> None:
    """Defense-in-depth AST check for DML statements before execution."""
    active_policy = policy or SafetyPolicy.load()
    clean = (sql or "").strip().rstrip(";")
    if not clean:
        raise WriteValidationError("Empty write SQL statement.")

    try:
        stmts = [s for s in sqlglot.parse(clean, read=dialect) if s is not None]
    except Exception as exc:
        raise WriteValidationError(f"Failed to parse write SQL: {exc}") from exc

    if len(stmts) != 1:
        raise WriteValidationError("Write SQL must contain exactly one statement.")

    root = stmts[0]
    op_upper = expected_operation.upper()
    expected_cls = {"INSERT": exp.Insert, "UPDATE": exp.Update, "DELETE": exp.Delete}.get(op_upper)
    if expected_cls is None or not isinstance(root, expected_cls):
        raise WriteValidationError(
            f"Root statement '{root.key.upper()}' does not match planned '{op_upper}'."
        )

    # Block any DDL nodes anywhere
    for forbidden in root.find_all((exp.Drop, exp.Alter, exp.Create, exp.Command, exp.Pragma)):
        raise WriteValidationError(f"Forbidden DDL/command node in write SQL: {forbidden.key}")

    # Enforce WHERE on UPDATE / DELETE unless explicitly unlocked
    if op_upper in ("UPDATE", "DELETE") and not allow_unfiltered:
        where_node = root.args.get("where")
        if where_node is None:
            raise WriteValidationError(
                f"{op_upper} without a WHERE clause is blocked by safety guard."
            )

    # Verify table & columns exist in live schema and obey SafetyPolicy
    schema_lower = {k.lower(): k for k in schema}
    referenced_tables: List[str] = []
    for tbl in root.find_all(exp.Table):
        t_low = tbl.name.lower()
        if t_low in active_policy.denied_tables:
            raise WriteValidationError(f"Write to system/denied table '{tbl.name}' is blocked.")
        if t_low not in schema_lower:
            raise WriteValidationError(f"Table '{tbl.name}' not found in live schema.")
        referenced_tables.append(schema_lower[t_low])

    if not referenced_tables:
        raise WriteValidationError("Write SQL references no valid table.")

    allowed_cols_lower = {c.lower() for c in schema[referenced_tables[0]].column_names}
    allowed_cols_lower.add("rowid")

    for col in root.find_all(exp.Column):
        c_low = col.name.lower()
        if c_low in active_policy.denied_columns:
            raise WriteValidationError(
                f"Access to denied sensitive column '{col.name}' is blocked."
            )
        for dc in active_policy.denied_columns:
            if c_low == dc or c_low.startswith(f"{dc}_") or c_low.endswith(f"_{dc}"):
                raise WriteValidationError(
                    f"Access to denied sensitive column '{col.name}' is blocked."
                )
        if c_low not in allowed_cols_lower:
            raise WriteValidationError(
                f"Column '{col.name}' does not exist in table '{referenced_tables[0]}'."
            )


def translate_db_error(err: Exception) -> str:
    """Convert raw constraint/FK/UNIQUE/type DB errors into plain English."""
    msg = str(err)
    low = msg.lower()
    if "foreign key constraint" in low:
        return "Cannot apply change because it references a missing related record (foreign key constraint)."
    if "unique constraint" in low or "duplicate" in low:
        return "A record with that unique value already exists (duplicate key)."
    if "not null constraint" in low:
        return f"A required column cannot be left empty ({msg})."
    if "check constraint" in low:
        return f"Value violates a table rule ({msg})."
    return f"Database rejected the change: {msg}"
