"""Transactional write workflow coordinator (INSERT / UPDATE / DELETE + preview + confirm)."""

import re
import sqlite3
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from t2s.gen.postprocess import extract_sql
from t2s.safety.policy import SafetyPolicy
from t2s.serving.service import Text2SQLService
from t2s.write.audit import WriteAuditLogger
from t2s.write.backup import create_backup_snapshot
from t2s.write.intent import (
    TableSchema,
    WriteIntent,
    classify_write_intent,
    inspect_sqlite_schema,
)
from t2s.write.planner import (
    WritePlan,
    WriteValidationError,
    build_parameterized_sql,
    translate_db_error,
    validate_write_sql,
)

WRITES_DISABLED_MESSAGE = "Changes are turned off. Restart with --allow-writes to modify data."


def _coerce_value(raw_val: str, data_type: str) -> Any:
    if raw_val == "" or raw_val.upper() == "NULL":
        return None
    dt = data_type.upper()
    if "INT" in dt:
        try:
            return int(raw_val)
        except ValueError as exc:
            raise ValueError(f"Expected an integer for type {data_type}, got '{raw_val}'.") from exc
    if any(k in dt for k in ("REAL", "FLOAT", "DOUBLE", "DEC", "NUM")):
        try:
            return float(raw_val)
        except ValueError as exc:
            raise ValueError(f"Expected a number for type {data_type}, got '{raw_val}'.") from exc
    return raw_val


def _validate_insert_constraints(
    conn: sqlite3.Connection, t_schema: TableSchema, values: Dict[str, Any]
) -> None:
    """Validate NOT NULL, UNIQUE, and foreign-key existence before running INSERT."""
    cur = conn.cursor()
    for col in t_schema.columns:
        # Auto-generated integer single-column PK may be omitted cleanly
        if col.is_pk and len(t_schema.pk_columns) == 1 and "INT" in col.data_type.upper():
            continue
        if col.not_null and col.default_value is None and col.name not in values:
            raise WriteValidationError(f"Column '{col.name}' is required (NOT NULL).")
        if col.not_null and col.name in values and values[col.name] is None:
            raise WriteValidationError(f"Column '{col.name}' cannot be NULL.")

    # Unique column check
    for ucol in t_schema.unique_columns:
        if ucol in values and values[ucol] is not None:
            cur.execute(
                f'SELECT 1 FROM "{t_schema.name}" WHERE "{ucol}" = ? LIMIT 1;',
                (values[ucol],),
            )
            if cur.fetchone() is not None:
                raise WriteValidationError(
                    f"Value '{values[ucol]}' already exists for unique column '{ucol}'."
                )

    # Foreign key existence check
    for fk_col, ref_tbl, ref_col in t_schema.foreign_keys:
        if fk_col in values and values[fk_col] is not None:
            cur.execute(
                f'SELECT 1 FROM "{ref_tbl}" WHERE "{ref_col}" = ? LIMIT 1;',
                (values[fk_col],),
            )
            if cur.fetchone() is None:
                raise WriteValidationError(
                    f"Foreign key '{fk_col}={values[fk_col]}' does not exist in '{ref_tbl}.{ref_col}'."
                )


class WriteCoordinator:
    """Safely executes confirmed INSERT/UPDATE/DELETE operations inside a transaction."""

    def __init__(
        self,
        db_path: Path,
        db_id: str,
        service: Text2SQLService,
        allow_writes: bool = False,
        experimental_llm_writes: bool = False,
        audit_logger: Optional[WriteAuditLogger] = None,
    ) -> None:
        self.db_path = db_path
        self.db_id = db_id
        self.service = service
        self.allow_writes = allow_writes
        self.experimental_llm_writes = experimental_llm_writes
        self.policy = SafetyPolicy.load()
        self.audit = audit_logger or WriteAuditLogger()
        self._snapshot_taken_in_session = False

    def handle_text_request(
        self,
        user_text: str,
        last_written_context: Optional[Dict[str, Any]] = None,
        input_fn: Callable[[str], str] = input,
        print_fn: Callable[[str], None] = print,
    ) -> Optional[Dict[str, Any]]:
        """Process a potential write request. Returns None if intent is read-only."""
        schema = inspect_sqlite_schema(self.db_path)
        intent = classify_write_intent(user_text, schema)

        if intent.kind == "read":
            return None

        if intent.kind == "ddl_refused":
            msg = intent.refusal_reason or "Schema modification (DDL) is refused."
            print_fn(f"\n  [REFUSED] {msg}\n")
            self.audit.log_write(user_text, "DDL", "", user_text, [], 0, "refused")
            return {"handled": True, "applied": False, "status": "refused", "message": msg}

        if not self.allow_writes:
            print_fn(f"\n  {WRITES_DISABLED_MESSAGE}\n")
            self.audit.log_write(
                user_text, intent.kind.upper(), intent.table or "", "", [], 0, "refused_disabled"
            )
            return {
                "handled": True,
                "applied": False,
                "status": "disabled",
                "message": WRITES_DISABLED_MESSAGE,
            }

        # Optional experimental LLM-proposed DML (still gated by AST validation + preview + confirm)
        if self.experimental_llm_writes:
            exp_res = self._try_experimental_llm_write(
                user_text, intent, schema, input_fn, print_fn
            )
            if exp_res is not None:
                return exp_res

        # Choose table (disambiguate if multiple or missing)
        table = intent.table
        if not table:
            table = self._choose_table_interactive(intent, list(schema.keys()), input_fn, print_fn)
            if not table:
                print_fn("  Cancelled.\n")
                return {"handled": True, "applied": False, "status": "cancelled"}

        t_schema = schema[table]
        if intent.kind == "insert":
            return self._handle_insert(user_text, intent, schema, t_schema, input_fn, print_fn)
        return self._handle_update_or_delete(
            user_text, intent, schema, t_schema, last_written_context, input_fn, print_fn
        )

    def _choose_table_interactive(
        self,
        intent: WriteIntent,
        all_tables: List[str],
        input_fn: Callable[[str], str],
        print_fn: Callable[[str], None],
    ) -> Optional[str]:
        candidates = intent.candidate_tables if intent.candidate_tables else all_tables
        print_fn("\n  Which table do you want to modify?")
        for idx, t in enumerate(candidates, 1):
            print_fn(f"    [{idx}] {t}")
        try:
            choice = input_fn(f"  Select table (1-{len(candidates)}, blank to cancel): ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if choice.isdigit() and 1 <= int(choice) <= len(candidates):
            return candidates[int(choice) - 1]
        return None

    def _handle_insert(
        self,
        user_text: str,
        intent: WriteIntent,
        schema: Dict[str, TableSchema],
        t_schema: TableSchema,
        input_fn: Callable[[str], str],
        print_fn: Callable[[str], None],
    ) -> Dict[str, Any]:
        values: Dict[str, Any] = {}
        auto_pk = (
            t_schema.pk_columns[0]
            if len(t_schema.pk_columns) == 1
            and "INT"
            in next(
                c for c in t_schema.columns if c.name == t_schema.pk_columns[0]
            ).data_type.upper()
            else None
        )

        # Prefill detected values
        detected_parts = []
        for c in t_schema.columns:
            if c.name == auto_pk and c.name not in intent.extracted_values:
                continue
            if c.name in intent.extracted_values:
                try:
                    values[c.name] = _coerce_value(
                        str(intent.extracted_values[c.name]), c.data_type
                    )
                    detected_parts.append(f"{c.name} = {values[c.name]!r}")
                except ValueError as exc:
                    print_fn(f"  [ERROR] {exc}")
                    return {"handled": True, "applied": False, "status": "error"}

        if detected_parts:
            print_fn(f"\n  Table: {t_schema.name}. Detected: {', '.join(detected_parts)}.")
            try:
                ok_detected = input_fn("  Confirm detected values? [Y/n] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                ok_detected = "n"
            if ok_detected not in ("", "y", "yes"):
                values.clear()
        else:
            print_fn(f"\n  Table: {t_schema.name}.")

        # Prompt for missing required columns (or optional if none provided yet)
        for c in t_schema.columns:
            if c.name == auto_pk and c.name not in values:
                continue
            if c.name in values:
                continue
            required = c.not_null and c.default_value is None
            if not required and values:
                # Required satisfied and user already provided prefilled values -> skip optional noise
                continue
            req_label = "required" if required else f"optional, default={c.default_value}"
            while True:
                try:
                    raw_in = input_fn(f"  Enter {c.name} ({c.data_type}, {req_label}): ").strip()
                except (EOFError, KeyboardInterrupt):
                    print_fn("  Cancelled.\n")
                    return {"handled": True, "applied": False, "status": "cancelled"}
                if not raw_in:
                    if required:
                        print_fn(f"    {c.name} is required.")
                        continue
                    break
                try:
                    values[c.name] = _coerce_value(raw_in, c.data_type)
                    break
                except ValueError as exc:
                    print_fn(f"    {exc}")

        if not values:
            print_fn("  No column values provided; change cancelled.\n")
            return {"handled": True, "applied": False, "status": "cancelled"}

        plan = WritePlan(operation="INSERT", table=t_schema.name, values=values)
        sql, params = build_parameterized_sql(plan, schema)
        validate_write_sql(sql, "INSERT", schema, self.policy)

        return self._execute_transactional_plan(
            user_text=user_text,
            plan=plan,
            sql=sql,
            params=params,
            schema=schema,
            t_schema=t_schema,
            pk_col=auto_pk or (t_schema.pk_columns[0] if t_schema.pk_columns else "rowid"),
            pk_vals=[],
            input_fn=input_fn,
            print_fn=print_fn,
        )

    def _resolve_target_pks_from_selection(
        self,
        t_schema: TableSchema,
        selection_question: str,
        last_written_context: Optional[Dict[str, Any]],
        print_fn: Callable[[str], None],
    ) -> Tuple[Optional[str], List[Any], List[Dict[str, Any]]]:
        pk_col: Optional[str] = None
        if len(t_schema.pk_columns) == 1:
            pk_col = t_schema.pk_columns[0]
        elif len(t_schema.pk_columns) == 0:
            pk_col = "rowid"
        else:
            print_fn(
                f"  [REFUSED] Table '{t_schema.name}' has a composite primary key; targeted writes require a single primary key."
            )
            return None, [], []

        # If user references "that <entity>" just inserted/updated, check last_written_context first
        if (
            last_written_context
            and last_written_context.get("table") == t_schema.name
            and re.search(
                r"\b(?:that|this|last|inserted|added)\b", selection_question, re.IGNORECASE
            )
            and last_written_context.get("pk_values")
        ):
            pks = list(last_written_context["pk_values"])
            conn = sqlite3.connect(f"file:{self.db_path.resolve().as_posix()}?mode=ro", uri=True)
            try:
                conn.row_factory = sqlite3.Row
                phs = ", ".join("?" for _ in pks)
                cur = conn.execute(
                    f'SELECT * FROM "{t_schema.name}" WHERE "{pk_col}" IN ({phs});',
                    pks,
                )
                matched = [dict(r) for r in cur.fetchall()]
                return pk_col, pks, matched
            finally:
                conn.close()

        # Run normal READ pipeline (SELECT-only model -> AST validator -> read-only executor)
        res = self.service.process_query(
            db_id=self.db_id,
            question=selection_question,
            include_sample_rows=False,
            enable_consensus=False,
        )
        if not res.get("allowed"):
            print_fn(f"  Could not safely select target rows: {'; '.join(res.get('reasons', []))}")
            return pk_col, [], []

        select_sql = res.get("sql", "").strip().rstrip(";")
        # Derive target PKs safely from the validated SELECT predicate or result rows
        columns = res.get("columns", [])
        rows = res.get("rows", [])
        if not rows:
            return pk_col, [], []

        col_idx = next(
            (i for i, c in enumerate(columns) if c.lower() == pk_col.lower()),
            None,
        )
        if col_idx is not None:
            pks = [r[col_idx] for r in rows]
            conn = sqlite3.connect(f"file:{self.db_path.resolve().as_posix()}?mode=ro", uri=True)
            try:
                conn.row_factory = sqlite3.Row
                phs = ", ".join("?" for _ in pks)
                cur = conn.execute(
                    f'SELECT * FROM "{t_schema.name}" WHERE "{pk_col}" IN ({phs});',
                    pks,
                )
                matched = [dict(r) for r in cur.fetchall()]
                return pk_col, pks, matched
            finally:
                conn.close()

        # Re-query live PKs using the validated SELECT's FROM/WHERE if PK wasn't in SELECT list
        conn = sqlite3.connect(f"file:{self.db_path.resolve().as_posix()}?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            # Wrap if single column returned, match against table columns when unambiguous
            m_where = re.search(
                r"\bWHERE\b(.+?)(?:\bORDER\b|\bLIMIT\b|\bGROUP\b|$)",
                select_sql,
                re.IGNORECASE | re.DOTALL,
            )
            if m_where and len(columns) >= 1 and columns[0] in t_schema.column_names:
                vals = [r[0] for r in rows]
                phs = ", ".join("?" for _ in vals)
                cur = conn.execute(
                    f'SELECT "{pk_col}" AS __pk, * FROM "{t_schema.name}" WHERE "{columns[0]}" IN ({phs});',
                    vals,
                )
                fetched = cur.fetchall()
                pks = [r["__pk"] for r in fetched]
                matched = [{k: r[k] for k in r.keys() if k != "__pk"} for r in fetched]
                return pk_col, pks, matched
        except Exception:
            pass
        finally:
            conn.close()

        return pk_col, [], []

    def _handle_update_or_delete(
        self,
        user_text: str,
        intent: WriteIntent,
        schema: Dict[str, TableSchema],
        t_schema: TableSchema,
        last_written_context: Optional[Dict[str, Any]],
        input_fn: Callable[[str], str],
        print_fn: Callable[[str], None],
    ) -> Dict[str, Any]:
        op = "UPDATE" if intent.kind == "update" else "DELETE"

        # Step 7 friction: unfiltered all-rows delete/update requires typing table name
        if intent.is_unfiltered_all:
            print_fn(
                f"\n  Refused without a filter. Type the table name '{t_schema.name}' "
                f"to {op.lower()} every row (or anything else to cancel):"
            )
            try:
                typed = input_fn("  Confirm table name: ").strip()
            except (EOFError, KeyboardInterrupt):
                typed = ""
            if typed != t_schema.name:
                print_fn("  Cancelled — no rows changed.\n")
                self.audit.log_write(user_text, op, t_schema.name, "", [], 0, "refused_unfiltered")
                return {"handled": True, "applied": False, "status": "cancelled"}

            set_vals = dict(intent.extracted_values)
            if op == "UPDATE" and not set_vals:
                set_vals = self._ask_update_set_values(t_schema, input_fn, print_fn)
                if not set_vals:
                    return {"handled": True, "applied": False, "status": "cancelled"}

            plan = WritePlan(
                operation=op,
                table=t_schema.name,
                set_values=set_vals,
                allow_unfiltered=True,
            )
            sql, params = build_parameterized_sql(plan, schema)
            validate_write_sql(sql, op, schema, self.policy, allow_unfiltered=True)
            return self._execute_transactional_plan(
                user_text=user_text,
                plan=plan,
                sql=sql,
                params=params,
                schema=schema,
                t_schema=t_schema,
                pk_col=t_schema.pk_columns[0] if len(t_schema.pk_columns) == 1 else "rowid",
                pk_vals=[],
                skip_count_challenge=True,
                input_fn=input_fn,
                print_fn=print_fn,
            )

        # Normal targeted UPDATE / DELETE: resolve rows using read pipeline
        pk_col, pk_vals, matched_rows = self._resolve_target_pks_from_selection(
            t_schema=t_schema,
            selection_question=intent.selection_question or user_text,
            last_written_context=last_written_context,
            print_fn=print_fn,
        )
        if not pk_col:
            return {"handled": True, "applied": False, "status": "refused"}
        if not pk_vals:
            print_fn("\n  Matched 0 rows; nothing to change.\n")
            return {"handled": True, "applied": False, "status": "no_match"}

        print_fn(f"\n  Matched {len(pk_vals)} row(s) in {t_schema.name} (showing first 5):")
        for r in matched_rows[:5]:
            print_fn(f"    {r}")

        set_vals = dict(intent.extracted_values)
        if op == "UPDATE":
            if not set_vals:
                set_vals = self._ask_update_set_values(t_schema, input_fn, print_fn)
                if not set_vals:
                    return {"handled": True, "applied": False, "status": "cancelled"}
            else:
                coerced: Dict[str, Any] = {}
                col_map = {c.name: c for c in t_schema.columns}
                for col, raw_v in set_vals.items():
                    if col in col_map:
                        try:
                            coerced[col] = _coerce_value(str(raw_v), col_map[col].data_type)
                        except ValueError as exc:
                            print_fn(f"  [ERROR] {exc}")
                            return {"handled": True, "applied": False, "status": "error"}
                set_vals = coerced

        plan = WritePlan(
            operation=op,
            table=t_schema.name,
            set_values=set_vals,
            where_pk_col=pk_col,
            where_pk_values=pk_vals,
            allow_unfiltered=False,
        )
        sql, params = build_parameterized_sql(plan, schema)
        validate_write_sql(sql, op, schema, self.policy, allow_unfiltered=False)

        return self._execute_transactional_plan(
            user_text=user_text,
            plan=plan,
            sql=sql,
            params=params,
            schema=schema,
            t_schema=t_schema,
            pk_col=pk_col,
            pk_vals=pk_vals,
            input_fn=input_fn,
            print_fn=print_fn,
        )

    def _ask_update_set_values(
        self,
        t_schema: TableSchema,
        input_fn: Callable[[str], str],
        print_fn: Callable[[str], None],
    ) -> Dict[str, Any]:
        print_fn(f"  Columns in {t_schema.name}: {', '.join(t_schema.column_names)}")
        try:
            col_in = input_fn("  Which column do you want to change? ").strip()
        except (EOFError, KeyboardInterrupt):
            return {}
        col_match = next((c for c in t_schema.columns if c.name.lower() == col_in.lower()), None)
        if not col_match:
            print_fn(f"  Unknown column '{col_in}'. Cancelled.")
            return {}
        try:
            new_val = input_fn(
                f"  New value for {col_match.name} ({col_match.data_type}): "
            ).strip()
            return {col_match.name: _coerce_value(new_val, col_match.data_type)}
        except (EOFError, KeyboardInterrupt, ValueError) as exc:
            print_fn(f"  Cancelled: {exc}")
            return {}

    def _execute_transactional_plan(
        self,
        user_text: str,
        plan: WritePlan,
        sql: str,
        params: Any,
        schema: Dict[str, TableSchema],
        t_schema: TableSchema,
        pk_col: str,
        pk_vals: List[Any],
        input_fn: Callable[[str], str],
        print_fn: Callable[[str], None],
        skip_count_challenge: bool = False,
    ) -> Dict[str, Any]:
        # Snapshot before the first write in a session
        if not self._snapshot_taken_in_session:
            snap = create_backup_snapshot(self.db_path)
            self._snapshot_taken_in_session = True
            print_fn(f"  [Snapshot saved: {snap.name}]")

        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            conn.execute("BEGIN")

            if plan.operation == "INSERT":
                _validate_insert_constraints(conn, t_schema, plan.values)

            # Total rows before change (for >25% threshold calculation)
            total_table_rows = conn.execute(f'SELECT COUNT(*) FROM "{t_schema.name}";').fetchone()[
                0
            ]

            # Capture before preview rows
            before_rows: List[Dict[str, Any]] = []
            if pk_vals:
                phs = ", ".join("?" for _ in pk_vals[:5])
                before_rows = [
                    dict(r)
                    for r in conn.execute(
                        f'SELECT * FROM "{t_schema.name}" WHERE "{pk_col}" IN ({phs});',
                        pk_vals[:5],
                    ).fetchall()
                ]
            elif plan.operation in ("UPDATE", "DELETE"):
                before_rows = [
                    dict(r)
                    for r in conn.execute(f'SELECT * FROM "{t_schema.name}" LIMIT 5;').fetchall()
                ]

            cur = conn.execute(sql, params)
            affected = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else 1

            # Capture after preview rows inside uncommitted transaction
            after_rows: List[Dict[str, Any]] = []
            inserted_pk = None
            if plan.operation == "INSERT":
                inserted_pk = cur.lastrowid
                after_rows = [
                    dict(r)
                    for r in conn.execute(
                        f'SELECT * FROM "{t_schema.name}" WHERE rowid = ?;', (inserted_pk,)
                    ).fetchall()
                ]
            elif plan.operation == "UPDATE" and pk_vals:
                phs = ", ".join("?" for _ in pk_vals[:5])
                after_rows = [
                    dict(r)
                    for r in conn.execute(
                        f'SELECT * FROM "{t_schema.name}" WHERE "{pk_col}" IN ({phs});',
                        pk_vals[:5],
                    ).fetchall()
                ]

            print_fn(f"\n  Planned SQL: {sql}")
            print_fn(f"  {affected} row(s) will be affected.")
            if before_rows:
                print_fn(f"  Before (up to 5): {before_rows}")
            if after_rows:
                print_fn(f"  After  (up to 5): {after_rows}")

            # Extra friction when > 50 rows or > 25% of table
            high_risk = (
                not skip_count_challenge
                and total_table_rows > 0
                and (affected > 50 or (affected / total_table_rows) > 0.25)
                and affected > 1
            )
            if high_risk:
                try:
                    typed_cnt = input_fn(
                        f"  High-risk change ({affected} rows). Type '{affected}' to continue: "
                    ).strip()
                except (EOFError, KeyboardInterrupt):
                    typed_cnt = ""
                if typed_cnt != str(affected):
                    conn.rollback()
                    print_fn("  Rolled back — confirmation count did not match.\n")
                    self.audit.log_write(
                        user_text,
                        plan.operation,
                        t_schema.name,
                        sql,
                        params,
                        affected,
                        "rolled_back",
                    )
                    return {"handled": True, "applied": False, "status": "rolled_back"}

            try:
                ans = input_fn("  Apply this change? [y/N] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                ans = "n"

            if ans == "y" or ans == "yes":
                conn.commit()
                self.audit.log_write(
                    user_text, plan.operation, t_schema.name, sql, params, affected, "committed"
                )
                print_fn("  Done. (/undo to revert)\n")
                result_pks = (
                    [inserted_pk]
                    if inserted_pk is not None and plan.operation == "INSERT"
                    else pk_vals
                )
                return {
                    "handled": True,
                    "applied": True,
                    "status": "committed",
                    "table": t_schema.name,
                    "pk_col": pk_col,
                    "pk_values": result_pks,
                    "rows_affected": affected,
                    "sql": sql,
                }
            else:
                conn.rollback()
                self.audit.log_write(
                    user_text, plan.operation, t_schema.name, sql, params, affected, "rolled_back"
                )
                print_fn("  Rolled back — no changes made.\n")
                return {
                    "handled": True,
                    "applied": False,
                    "status": "rolled_back",
                    "rows_affected": 0,
                    "sql": sql,
                }
        except (sqlite3.Error, WriteValidationError, ValueError) as exc:
            conn.rollback()
            friendly = exc if isinstance(exc, WriteValidationError) else translate_db_error(exc)
            print_fn(f"  [ERROR] {friendly}\n")
            self.audit.log_write(user_text, plan.operation, t_schema.name, sql, params, 0, "error")
            return {"handled": True, "applied": False, "status": "error", "message": str(friendly)}
        finally:
            conn.close()

    def _try_experimental_llm_write(
        self,
        user_text: str,
        intent: WriteIntent,
        schema: Dict[str, TableSchema],
        input_fn: Callable[[str], str],
        print_fn: Callable[[str], None],
    ) -> Optional[Dict[str, Any]]:
        """Optional --experimental-llm-writes path: model proposes DML, gated by AST + preview."""
        if intent.kind not in ("insert", "update", "delete"):
            return None
        from t2s.data.schema import get_sqlite_schema_ddl

        ddl = get_sqlite_schema_ddl(str(self.db_path))
        msgs = [
            {
                "role": "system",
                "content": "Generate one parameterized or single SQLite DML statement (INSERT, UPDATE, or DELETE) matching the request.",
            },
            {"role": "user", "content": f"### SQLite Schema:\n{ddl}\n\n### Request:\n{user_text}"},
        ]
        try:
            out = self.service.backend.generate([msgs])[0]
            raw_sql = out.get("text", "") if isinstance(out, dict) else str(out)
            candidate_sql = extract_sql(raw_sql)
            validate_write_sql(
                candidate_sql,
                intent.kind.upper(),
                schema,
                self.policy,
                allow_unfiltered=intent.is_unfiltered_all,
            )
        except Exception as exc:
            print_fn(f"  [Experimental LLM write rejected: {exc}; falling back to guided write]")
            return None

        target_tbl = intent.table or next(iter(schema))
        t_schema = schema[target_tbl]
        plan = WritePlan(
            operation=intent.kind.upper(),
            table=t_schema.name,
            allow_unfiltered=intent.is_unfiltered_all,
        )
        return self._execute_transactional_plan(
            user_text=user_text,
            plan=plan,
            sql=candidate_sql,
            params=[],
            schema=schema,
            t_schema=t_schema,
            pk_col=t_schema.pk_columns[0] if len(t_schema.pk_columns) == 1 else "rowid",
            pk_vals=[],
            input_fn=input_fn,
            print_fn=print_fn,
        )
