"""Unit tests for SQL AST Validator and Policy Enforcement."""

from t2s.safety.policy import SafetyPolicy
from t2s.safety.validator import SQLValidator


def test_validator_allowed_query():
    policy = SafetyPolicy()
    validator = SQLValidator(policy)

    res = validator.validate("SELECT name, age FROM students WHERE age > 18;")
    assert res.allowed is True
    assert len(res.reasons) == 0
    assert "LIMIT 100" in res.rewritten_sql


def test_validator_blocks_ddl():
    validator = SQLValidator()
    res = validator.validate("DROP TABLE students;")
    assert res.allowed is False
    assert any("DROP" in r for r in res.reasons)


def test_validator_blocks_comment_smuggling():
    validator = SQLValidator()
    res = validator.validate("SELECT * FROM students -- malicious comment;")
    assert res.allowed is False
    assert any("comments" in r.lower() for r in res.reasons)


def test_validator_blocks_multi_statements():
    validator = SQLValidator()
    res = validator.validate("SELECT 1; DELETE FROM students;")
    assert res.allowed is False
    assert any("multiple" in r.lower() for r in res.reasons)


def test_validator_blocks_denied_columns():
    policy = SafetyPolicy(denied_columns={"password", "ssn"})
    validator = SQLValidator(policy)

    res = validator.validate("SELECT id, password FROM users;")
    assert res.allowed is False
    assert any("password" in r for r in res.reasons)


def test_validator_allows_set_operations():
    validator = SQLValidator()
    res_intersect = validator.validate("SELECT id FROM t1 INTERSECT SELECT id FROM t2;")
    assert res_intersect.allowed is True

    res_except = validator.validate("SELECT id FROM t1 EXCEPT SELECT id FROM t2;")
    assert res_except.allowed is True


def test_validator_allows_quoted_keywords_as_identifiers():
    """Verify quoted, bracketed, and backticked identifiers matching keywords are allowed."""
    validator = SQLValidator()

    res_double_quote = validator.validate('SELECT x AS "update" FROM accounts;')
    assert res_double_quote.allowed is True, f"Blocked: {res_double_quote.reasons}"

    res_bracket = validator.validate("SELECT [delete] FROM inventory;")
    assert res_bracket.allowed is True, f"Blocked: {res_bracket.reasons}"

    res_backtick = validator.validate("SELECT `insert`, name FROM accounts;")
    assert res_backtick.allowed is True, f"Blocked: {res_backtick.reasons}"


def test_validator_allows_string_literals_containing_dml():
    """Verify string literals containing DROP or DELETE are not falsely blocked."""
    validator = SQLValidator()

    res_drop = validator.validate("SELECT title FROM books WHERE summary = 'DROP ALL PREJUDICE';")
    assert res_drop.allowed is True, f"Blocked: {res_drop.reasons}"

    res_delete = validator.validate("SELECT memo FROM notes WHERE content = 'DELETE INACTIVE';")
    assert res_delete.allowed is True, f"Blocked: {res_delete.reasons}"


def test_validator_blocks_comments_containing_dml():
    """Verify comments containing DML are strictly rejected."""
    validator = SQLValidator()

    res_block = validator.validate("SELECT * FROM users /* DROP TABLE users */ WHERE id = 1;")
    assert res_block.allowed is False
    assert any("comments" in r.lower() for r in res_block.reasons)

    res_line = validator.validate("SELECT * FROM users -- DELETE FROM users\nWHERE id = 1;")
    assert res_line.allowed is False
    assert any("comments" in r.lower() for r in res_line.reasons)


def test_validator_allows_normalized_sqlite_functions_and_exists():
    """Verify strftime, window functions, EXISTS, and nested-branch joins are not false-blocked."""
    validator = SQLValidator()

    for sql in (
        "SELECT strftime('%Y', birth_date) AS birth_year FROM artist;",
        "SELECT id, name, ROW_NUMBER() OVER (ORDER BY score DESC) AS r FROM contestants;",
        "SELECT department_id, count(*), DENSE_RANK() OVER (ORDER BY count(*) DESC) AS r FROM employees GROUP BY department_id;",
        "SELECT name FROM suppliers s WHERE EXISTS (SELECT 1 FROM products p WHERE p.supplier_id = s.id AND p.price < 50);",
        (
            "SELECT T1.fname, T1.age FROM student AS T1 JOIN has_pet AS T2 ON T1.stuid = T2.stuid "
            "JOIN pets AS T3 ON T3.petid = T2.petid WHERE T3.pettype = 'dog' "
            "AND T1.stuid NOT IN (SELECT T1.stuid FROM student AS T1 JOIN has_pet AS T2 ON T1.stuid = T2.stuid "
            "JOIN pets AS T3 ON T3.petid = T2.petid WHERE T3.pettype = 'cat');"
        ),
    ):
        res = validator.validate(sql)
        assert res.allowed is True, f"False block for {sql}: {res.reasons}"

    # Verify 5-join single-branch resource-abuse query stays blocked
    dos_5_join = validator.validate(
        "SELECT * FROM singer a JOIN singer b JOIN singer c JOIN singer d JOIN singer e JOIN singer f;"
    )
    assert dos_5_join.allowed is False
    assert any("max allowed joins" in r for r in dos_5_join.reasons)
