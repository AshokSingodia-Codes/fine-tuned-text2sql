"""Post-processing and sanitization for generated SQL outputs."""

import re

_SQL_START_RE = re.compile(
    r"(?im)^\s*(?:WITH|SELECT|INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|PRAGMA|ATTACH|VACUUM|EXPLAIN)\b"
)
_INLINE_SQL_START_RE = re.compile(
    r"(?is)\b(?:SELECT|WITH|INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|PRAGMA|ATTACH|VACUUM)\b"
)
_FENCE_BLOCK_RE = re.compile(r"```(?:sql|sqlite)?\s*\n?(.*?)\n?```", re.IGNORECASE | re.DOTALL)


def _slice_first_statement(sql_text: str) -> str:
    """Keep only the first SQL statement, ignoring semicolons inside quotes/comments."""
    in_single = False
    in_double = False
    in_backtick = False
    in_line_comment = False
    in_block_comment = False
    n = len(sql_text)
    i = 0

    while i < n:
        ch = sql_text[i]
        nxt = sql_text[i + 1] if i + 1 < n else ""

        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue

        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue

        if in_single:
            if ch == "'" and nxt == "'":
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue

        if in_double:
            if ch == '"' and nxt == '"':
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue

        if in_backtick:
            if ch == "`":
                in_backtick = False
            i += 1
            continue

        if ch == "-" and nxt == "-":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch == "`":
            in_backtick = True
        elif ch == ";":
            return sql_text[: i + 1].strip()

        i += 1

    return sql_text.strip()


def extract_sql(text: str) -> str:
    """Extract clean single-statement SQL from raw LLM text.

    Strips markdown code fences, leading conversational prose, and any
    trailing statements or explanations after the first statement.
    """
    if not text or not text.strip():
        return ""

    cleaned = text.strip()

    # 1. Extract from fenced markdown code block if present
    fence_match = _FENCE_BLOCK_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    elif cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:sql|sqlite)?\s*", "", cleaned, flags=re.IGNORECASE).strip()
        cleaned = cleaned.rstrip("`").strip()

    if not cleaned:
        return ""

    # 2. Strip leading conversational prose if SQL begins on a later line or after a colon
    if not _SQL_START_RE.match(cleaned):
        line_match = _SQL_START_RE.search(cleaned)
        if line_match:
            cleaned = cleaned[line_match.start() :].strip()
        else:
            colon_idx = cleaned.find(":")
            if colon_idx != -1:
                after_colon = cleaned[colon_idx + 1 :].strip()
                inline_m = _INLINE_SQL_START_RE.match(after_colon)
                if inline_m:
                    cleaned = after_colon
                else:
                    sub_m = _INLINE_SQL_START_RE.search(cleaned)
                    if sub_m:
                        cleaned = cleaned[sub_m.start() :].strip()
            else:
                sub_m = _INLINE_SQL_START_RE.search(cleaned)
                if sub_m and re.match(
                    r"^(?:here|sure|certainly|below|the|this|try|you)\b", cleaned, re.IGNORECASE
                ):
                    cleaned = cleaned[sub_m.start() :].strip()

    # 3. Keep only the first statement (up to first unquoted ';')
    first_stmt = _slice_first_statement(cleaned)

    # 4. If no semicolon was found and trailing blank line / prose explanation exists, drop prose
    if not first_stmt.endswith(";"):
        lines = first_stmt.splitlines()
        kept_lines = []
        for idx, line in enumerate(lines):
            stripped = line.strip()
            if idx > 0 and not stripped:
                break
            if idx > 0 and re.match(
                r"^(?:note:|explanation:|this query|the above|here\b)", stripped, re.IGNORECASE
            ):
                break
            kept_lines.append(line)
        first_stmt = "\n".join(kept_lines).strip()

    return first_stmt
