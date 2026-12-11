"""Unit tests for SQL output post-processing (`t2s.gen.postprocess.extract_sql`)."""

from t2s.gen.postprocess import extract_sql


def test_extract_sql_strips_markdown_fences() -> None:
    raw = "```sql\nSELECT name, country FROM artist;\n```"
    assert extract_sql(raw) == "SELECT name, country FROM artist;"


def test_extract_sql_strips_unclosed_fence() -> None:
    raw = "```sqlite\nSELECT COUNT(*) FROM album;"
    assert extract_sql(raw) == "SELECT COUNT(*) FROM album;"


def test_extract_sql_strips_leading_prose_and_trailing_explanation() -> None:
    raw = (
        "Sure! Here is the SQL query you requested:\n"
        "SELECT Name FROM Genre ORDER BY Name;\n\n"
        "This returns all genres alphabetically."
    )
    assert extract_sql(raw) == "SELECT Name FROM Genre ORDER BY Name;"


def test_extract_sql_keeps_first_statement_only() -> None:
    raw = "SELECT 1; DROP TABLE Album;"
    assert extract_sql(raw) == "SELECT 1;"


def test_extract_sql_preserves_semicolon_inside_string_literal() -> None:
    raw = "SELECT ';' AS sep FROM artist WHERE name = 'a;b'; SELECT 2;"
    assert extract_sql(raw) == "SELECT ';' AS sep FROM artist WHERE name = 'a;b';"


def test_extract_sql_handles_empty_and_whitespace() -> None:
    assert extract_sql("") == ""
    assert extract_sql("   \n\t  ") == ""


def test_extract_sql_preserves_non_select_for_validator_to_block() -> None:
    assert extract_sql("DROP TABLE Album;") == "DROP TABLE Album;"
