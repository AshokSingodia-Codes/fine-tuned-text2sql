"""Intent detection and schema inspection for write requests (INSERT / UPDATE / DELETE)."""

import re
import sqlite3
from dataclasses import dataclass, field
from difflib import get_close_matches
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class ColumnMeta:
    """Column metadata extracted from live database schema."""

    name: str
    data_type: str
    not_null: bool
    default_value: Any
    is_pk: bool


@dataclass
class TableSchema:
    """Table schema details needed for write validation and planning."""

    name: str
    columns: List[ColumnMeta] = field(default_factory=list)
    foreign_keys: List[Tuple[str, str, str]] = field(
        default_factory=list
    )  # (col, ref_tbl, ref_col)
    unique_columns: List[str] = field(default_factory=list)

    @property
    def column_names(self) -> List[str]:
        return [c.name for c in self.columns]

    @property
    def pk_columns(self) -> List[str]:
        return [c.name for c in self.columns if c.is_pk]


@dataclass
class WriteIntent:
    """Classified write request derived from user natural language."""

    kind: str  # "read" | "insert" | "update" | "delete" | "ddl_refused"
    raw_text: str
    table: Optional[str] = None
    candidate_tables: List[str] = field(default_factory=list)
    extracted_values: Dict[str, Any] = field(default_factory=dict)
    selection_question: Optional[str] = None
    is_unfiltered_all: bool = False
    refusal_reason: Optional[str] = None


_DDL_PATTERNS = re.compile(
    r"\b(?:drop\s+table|drop\s+database|drop\s+view|alter\s+table|create\s+table|"
    r"create\s+index|truncate\s+table|truncate)\b",
    re.IGNORECASE,
)

_INSERT_VERB_RE = re.compile(
    r"^(?:please\s+)?(?:add|insert|create|register|new)\b",
    re.IGNORECASE,
)
_UPDATE_VERB_RE = re.compile(
    r"^(?:please\s+)?(?:change|update|modify|edit|set|rename|replace)\b",
    re.IGNORECASE,
)
_DELETE_VERB_RE = re.compile(
    r"^(?:please\s+)?(?:delete|remove|erase|purge|clear)\b",
    re.IGNORECASE,
)


def inspect_sqlite_schema(db_path: Path) -> Dict[str, TableSchema]:
    """Read live SQLite table schemas, columns, PKs, FKs, and unique indexes."""
    conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        )
        tables = [r[0] for r in cur.fetchall()]
        result: Dict[str, TableSchema] = {}
        for tbl in tables:
            cur.execute(f"PRAGMA table_info('{tbl}');")
            cols = [
                ColumnMeta(
                    name=r[1],
                    data_type=(r[2] or "TEXT").upper(),
                    not_null=bool(r[3]),
                    default_value=r[4],
                    is_pk=bool(r[5]),
                )
                for r in cur.fetchall()
            ]
            cur.execute(f"PRAGMA foreign_key_list('{tbl}');")
            fks = [(r[3], r[2], r[4]) for r in cur.fetchall() if r[3] and r[2] and r[4]]

            unique_cols: List[str] = []
            cur.execute(f"PRAGMA index_list('{tbl}');")
            for idx_row in cur.fetchall():
                if idx_row[2]:  # unique flag
                    idx_name = idx_row[1]
                    cur.execute(f"PRAGMA index_info('{idx_name}');")
                    idx_cols = [ir[2] for ir in cur.fetchall() if ir[2]]
                    if len(idx_cols) == 1:
                        unique_cols.append(idx_cols[0])

            result[tbl] = TableSchema(
                name=tbl, columns=cols, foreign_keys=fks, unique_columns=unique_cols
            )
        return result
    finally:
        conn.close()


def _normalize_token(s: str) -> str:
    low = s.strip().lower()
    if low.endswith("ies") and len(low) > 4:
        return low[:-3] + "y"
    if low.endswith("s") and not low.endswith("ss") and len(low) > 3:
        return low[:-1]
    return low


def match_table_name(text: str, schema_tables: List[str]) -> Tuple[Optional[str], List[str]]:
    """Match a table name from user text against live schema (supports singular/plural & fuzzy)."""
    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text)
    stop = {
        "a",
        "an",
        "the",
        "all",
        "new",
        "row",
        "record",
        "entry",
        "in",
        "into",
        "from",
        "to",
        "of",
        "for",
        "with",
        "where",
        "that",
        "this",
        "add",
        "insert",
        "create",
        "update",
        "change",
        "set",
        "delete",
        "remove",
        "named",
        "called",
        "name",
    }

    exact_matches: List[str] = []
    for tbl in schema_tables:
        tbl_norm = _normalize_token(tbl)
        for tok in tokens:
            if tok.lower() in stop:
                continue
            if tok.lower() == tbl.lower() or _normalize_token(tok) == tbl_norm:
                if tbl not in exact_matches:
                    exact_matches.append(tbl)
    if len(exact_matches) == 1:
        return exact_matches[0], exact_matches
    if len(exact_matches) > 1:
        return None, exact_matches

    # Fuzzy fallback
    norm_map = {t.lower(): t for t in schema_tables}
    candidates: List[str] = []
    for tok in tokens:
        if len(tok) < 3 or tok.lower() in stop:
            continue
        close = get_close_matches(_normalize_token(tok), list(norm_map.keys()), n=2, cutoff=0.75)
        for c in close:
            orig = norm_map[c]
            if orig not in candidates:
                candidates.append(orig)
    if len(candidates) == 1:
        return candidates[0], candidates
    return None, candidates


def _resolve_column_name(raw_col: str, table_schema: Optional[TableSchema]) -> str:
    if not table_schema:
        return raw_col.strip()
    target = raw_col.strip().lower().replace(" ", "_")
    for c in table_schema.columns:
        if c.name.lower() == target or c.name.lower() == raw_col.strip().lower():
            return c.name
    close = get_close_matches(
        target, [c.name.lower() for c in table_schema.columns], n=1, cutoff=0.75
    )
    if close:
        for c in table_schema.columns:
            if c.name.lower() == close[0]:
                return c.name
    return raw_col.strip()


def _extract_insert_values(text: str, table_schema: Optional[TableSchema]) -> Dict[str, Any]:
    vals: Dict[str, Any] = {}
    # Match key = 'value' or key = value
    for m in re.finditer(
        r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:'([^']*)'|\"([^\"]*)\"|([^,\s]+))", text
    ):
        col = _resolve_column_name(m.group(1), table_schema)
        val = (
            m.group(2)
            if m.group(2) is not None
            else (m.group(3) if m.group(3) is not None else m.group(4))
        )
        vals[col] = val

    # Match "named X" or "called X" (strip trailing clauses like "and email ...")
    m_named = re.search(
        r"\b(?:named|called)\s+(?:'([^']+)'|\"([^\"]+)\"|([A-Za-z0-9_ .\-&/]+?))(?=\s+(?:with|and|where|$)|\s*$)",
        text,
        re.IGNORECASE,
    )
    if m_named:
        name_val = next(g for g in m_named.groups() if g is not None).strip()
        name_col = _resolve_column_name("name", table_schema)
        if table_schema and name_col not in table_schema.column_names:
            for c in table_schema.columns:
                if "name" in c.name.lower() or "title" in c.name.lower():
                    name_col = c.name
                    break
        vals.setdefault(name_col, name_val)

    # Match "with <col> <val> [and <col2> <val2>]" when no '=' used
    m_with = re.search(r"\bwith\s+(.+)$", text, re.IGNORECASE)
    if m_with:
        parts = re.split(r"\s+and\s+|,\s*", m_with.group(1).strip())
        for part in parts:
            if "=" in part:
                continue
            m_kv = re.match(
                r"^([A-Za-z_][A-Za-z0-9_]*)\s+(?:'([^']*)'|\"([^\"]*)\"|(.+))$",
                part.strip(),
            )
            if m_kv and table_schema:
                raw_k = m_kv.group(1)
                resolved_k = _resolve_column_name(raw_k, table_schema)
                if resolved_k in table_schema.column_names:
                    val = (
                        m_kv.group(2)
                        if m_kv.group(2) is not None
                        else (m_kv.group(3) if m_kv.group(3) is not None else m_kv.group(4))
                    )
                    vals.setdefault(resolved_k, str(val).strip())

    return vals


def _extract_update_set_and_selection(
    text: str, table: Optional[str], table_schema: Optional[TableSchema]
) -> Tuple[Dict[str, Any], str]:
    set_vals: Dict[str, Any] = {}
    cleaned = text.strip().rstrip(".!")

    # Pattern 1: "change/set [the] <col> [of <subject>] to <new_val>"
    m_change = re.match(
        r"^(?:please\s+)?(?:change|update|set)\s+(?:the\s+)?([A-Za-z_][A-Za-z0-9_]*)\s+(?:of|for)\s+(.+?)\s+to\s+(?:'([^']*)'|\"([^\"]*)\"|(.+))$",
        cleaned,
        re.IGNORECASE,
    )
    if m_change:
        col = _resolve_column_name(m_change.group(1), table_schema)
        target_desc = m_change.group(2).strip()
        new_val = next(g for g in m_change.groups()[2:] if g is not None).strip()
        set_vals[col] = new_val
        return set_vals, f"Show {target_desc}"

    # Pattern 2: "update <table> <where_desc> set <col> = <val>" or "set <col> to <val>"
    m_set = re.search(
        r"\bset\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:=|to)\s*(?:'([^']*)'|\"([^\"]*)\"|([^,;]+))(?:\s+where\s+(.+))?$",
        cleaned,
        re.IGNORECASE,
    )
    if m_set:
        col = _resolve_column_name(m_set.group(1), table_schema)
        new_val = next(g for g in m_set.groups()[1:4] if g is not None).strip()
        set_vals[col] = new_val
        prefix = cleaned[: m_set.start()].strip()
        prefix = re.sub(
            r"^(?:please\s+)?(?:update|change|modify)\s+", "", prefix, flags=re.IGNORECASE
        )
        if m_set.group(5):
            return set_vals, f"Show {table or prefix} where {m_set.group(5).strip()}"
        if prefix:
            return set_vals, f"Show {prefix}"
        return set_vals, f"Show all {table or 'records'}"

    # Pattern 3: "rename <subject> to <new_val>"
    m_rename = re.match(
        r"^(?:please\s+)?rename\s+(.+?)\s+to\s+(?:'([^']*)'|\"([^\"]*)\"|(.+))$",
        cleaned,
        re.IGNORECASE,
    )
    if m_rename:
        target_desc = m_rename.group(1).strip()
        new_val = next(g for g in m_rename.groups()[1:] if g is not None).strip()
        col = _resolve_column_name("name", table_schema)
        if table_schema and col not in table_schema.column_names:
            for c in table_schema.columns:
                if "name" in c.name.lower() or "title" in c.name.lower():
                    col = c.name
                    break
        set_vals[col] = new_val
        return set_vals, f"Show {target_desc}"

    # Fallback selection question
    sel = re.sub(
        r"^(?:please\s+)?(?:update|change|modify|edit)\s+", "Show ", cleaned, flags=re.IGNORECASE
    )
    return set_vals, sel


def classify_write_intent(text: str, schema: Dict[str, TableSchema]) -> WriteIntent:
    """Rule-based classifier distinguishing read, insert, update, delete, and refused DDL."""
    raw = (text or "").strip()
    if not raw:
        return WriteIntent(kind="read", raw_text=raw)

    # Refuse destructive/schema DDL immediately with plain-English explanation
    if _DDL_PATTERNS.search(raw):
        return WriteIntent(
            kind="ddl_refused",
            raw_text=raw,
            refusal_reason=(
                "Schema-altering operations (DROP, ALTER, CREATE TABLE, TRUNCATE) are refused for safety. "
                "Only row-level INSERT, UPDATE, and DELETE on existing tables are supported."
            ),
        )

    table_names = list(schema.keys())

    # 1. INSERT
    if _INSERT_VERB_RE.match(raw):
        tbl, candidates = match_table_name(raw, table_names)
        t_schema = schema.get(tbl) if tbl else None
        vals = _extract_insert_values(raw, t_schema)
        return WriteIntent(
            kind="insert",
            raw_text=raw,
            table=tbl,
            candidate_tables=candidates,
            extracted_values=vals,
        )

    # 2. DELETE
    if _DELETE_VERB_RE.match(raw):
        tbl, candidates = match_table_name(raw, table_names)
        unfiltered = bool(
            re.match(
                r"^(?:please\s+)?(?:delete|remove|erase|purge|clear)\s+(?:all|every)\b",
                raw,
                re.IGNORECASE,
            )
            and not re.search(
                r"\b(?:where|from\s+[A-Za-z]+\s+where|with|in|named)\b", raw, re.IGNORECASE
            )
        )
        # "delete all artists" -> unfiltered=True
        if re.match(
            r"^(?:please\s+)?(?:delete|remove|erase)\s+(?:all|every)\s+[A-Za-z_][A-Za-z0-9_]*\s*$",
            raw.strip(),
            re.IGNORECASE,
        ):
            unfiltered = True
        sel_q = re.sub(
            r"^(?:please\s+)?(?:delete|remove|erase|purge|clear)\s+",
            "Show ",
            raw,
            flags=re.IGNORECASE,
        )
        return WriteIntent(
            kind="delete",
            raw_text=raw,
            table=tbl,
            candidate_tables=candidates,
            selection_question=sel_q,
            is_unfiltered_all=unfiltered,
        )

    # 3. UPDATE
    if _UPDATE_VERB_RE.match(raw):
        # Avoid false-positive if "set" in read context? Only treat "set" as update if "=" or "to" exists
        if raw.lower().startswith("set ") and not re.search(r"(=|\bto\b)", raw, re.IGNORECASE):
            return WriteIntent(kind="read", raw_text=raw)
        tbl, candidates = match_table_name(raw, table_names)
        t_schema = schema.get(tbl) if tbl else None
        unfiltered = bool(
            re.search(r"\b(?:update|change|set)\s+all\b", raw, re.IGNORECASE)
            and not re.search(r"\bwhere\b", raw, re.IGNORECASE)
        )
        set_vals, sel_q = _extract_update_set_and_selection(raw, tbl, t_schema)
        return WriteIntent(
            kind="update",
            raw_text=raw,
            table=tbl,
            candidate_tables=candidates,
            extracted_values=set_vals,
            selection_question=sel_q,
            is_unfiltered_all=unfiltered,
        )

    return WriteIntent(kind="read", raw_text=raw)
