"""Schema pruning for wide databases (>1,200 estimated tokens) using keyword overlap + 1-hop FKs."""

import logging
import re
from typing import List, Optional, Set, Tuple

from t2s.db.adapters.base import SchemaModel

logger = logging.getLogger(__name__)

DEFAULT_SCHEMA_TOKEN_BUDGET = 1200


def estimate_tokens(text: str) -> int:
    """Fast heuristic token count (~4 chars/token) requiring no external tokenizer."""
    if not text:
        return 0
    return max(1, len(text) // 4)


def _stem_token(tok: str) -> str:
    low = tok.lower()
    if low.endswith("ies") and len(low) > 4:
        return low[:-3] + "y"
    if low.endswith("s") and not low.endswith("ss") and len(low) > 3:
        return low[:-1]
    return low


def _tokenize_words(text: str) -> Set[str]:
    words = re.findall(r"[A-Za-z0-9]+", text or "")
    out: Set[str] = set()
    for w in words:
        # Also split snake_case / CamelCase pieces
        parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)|\d+", w)
        for p in [w, *parts]:
            out.add(p.lower())
            out.add(_stem_token(p))
    return out


def prune_schema_ddl(
    schema_model: SchemaModel,
    question: Optional[str] = None,
    token_budget: int = DEFAULT_SCHEMA_TOKEN_BUDGET,
    top_k: int = 6,
) -> Tuple[str, List[str]]:
    """Prune wide schemas to top-K question-relevant tables plus 1-hop FK neighbors.

    For small schemas (<= token_budget), returns the full DDL unchanged with zero dropped tables.
    """
    full_ddl = schema_model.to_sqlite_ddl()
    if not question or estimate_tokens(full_ddl) <= token_budget:
        return full_ddl, []

    q_tokens = _tokenize_words(question)
    scored: List[Tuple[int, int, str]] = []
    for idx, tbl in enumerate(schema_model.tables):
        tbl_tokens = _tokenize_words(tbl.name)
        col_tokens: Set[str] = set()
        for col in tbl.columns:
            col_tokens |= _tokenize_words(col.name)
        # Weight table-name hits higher than column-name hits
        score = len(q_tokens & tbl_tokens) * 3 + len(q_tokens & col_tokens)
        scored.append((score, -idx, tbl.name))

    scored.sort(reverse=True)
    seed_tables = {name for score, _, name in scored[:top_k] if score > 0}
    if not seed_tables:
        seed_tables = {name for _, _, name in scored[:top_k]}

    # Expand 1-hop along bidirectional FK edges to preserve join paths
    expanded: Set[str] = set(seed_tables)
    for tbl in schema_model.tables:
        for fk in tbl.foreign_keys:
            if tbl.name in seed_tables:
                expanded.add(fk.ref_table)
            if fk.ref_table in seed_tables:
                expanded.add(tbl.name)

    # If still over budget after FK expansion, prioritize seed tables and fit within budget
    selected = set(expanded)
    pruned_ddl = schema_model.to_sqlite_ddl(include_tables=selected)
    if estimate_tokens(pruned_ddl) > token_budget and len(selected) > len(seed_tables):
        selected = set(seed_tables)
        pruned_ddl = schema_model.to_sqlite_ddl(include_tables=selected)

    dropped = [t.name for t in schema_model.tables if t.name not in selected]
    if dropped:
        logger.info(
            "Pruned schema DDL from %d to %d tables (~%d tokens). Dropped: %s",
            len(schema_model.tables),
            len(selected),
            estimate_tokens(pruned_ddl),
            ", ".join(dropped),
        )
    return pruned_ddl, dropped
