"""Phase 3 tests for ConversationSession, FollowUpResolver, clarifying prompts, and dataset."""

import json
import sqlite3
from pathlib import Path
from typing import List

from t2s.chat.followup import FollowUpResolver, RuleBasedFollowUpResolver
from t2s.chat.session import ConversationSession
from t2s.cli.main import run_interactive_repl
from t2s.db.resolve import resolve_database
from t2s.eval.exec_eval import execute_sql_query
from t2s.gen.backends import MockBackend
from t2s.serving.service import Text2SQLService


def test_session_bounds_turns_and_sample_rows_and_resets() -> None:
    session = ConversationSession(db_id="chinook", max_turns=5)
    for i in range(7):
        session.record_turn(
            question=f"q{i}",
            standalone_question=f"sq{i}",
            sql=f"SELECT {i};",
            columns=["c"],
            rows=[[1], [2], [3], [4], [5]],
            row_count=5,
        )
    assert len(session.turns) == 5
    assert session.turns[0].question == "q2"
    assert len(session.turns[-1].sample_rows) == 3

    session.switch_db("chinook")
    assert len(session.turns) == 5
    session.switch_db("other_db")
    assert len(session.turns) == 0


def test_rule_based_followup_acceptance_chain() -> None:
    session = ConversationSession(db_id="chinook", max_turns=5)
    resolver = RuleBasedFollowUpResolver()

    r1 = resolver.resolve("Show customers from Germany", session)
    assert not r1.is_followup
    assert r1.standalone_question == "Show customers from Germany"
    session.record_turn("Show customers from Germany", r1.standalone_question, "SELECT ...")

    r2 = resolver.resolve("how many are there?", session)
    assert r2.is_followup
    assert r2.standalone_question == "How many customers from Germany are there?"
    session.record_turn("how many are there?", r2.standalone_question, "SELECT COUNT(*) ...")

    r3 = resolver.resolve("only those with an invoice over 5", session)
    assert r3.is_followup
    assert (
        r3.standalone_question
        == "How many customers from Germany with an invoice over 5 are there?"
    )


def test_low_confidence_asks_clarifying_question_instead_of_guessing() -> None:
    resolver = FollowUpResolver(strategy="rule_based")
    empty_session = ConversationSession(db_id="chinook")

    r_no_ctx = resolver.resolve("how many are there?", empty_session)
    assert r_no_ctx.clarifying_question is not None
    assert r_no_ctx.confidence < 0.5

    empty_session.record_turn(
        "Show customers from Germany", "Show customers from Germany", "SELECT 1;"
    )
    r_vague = resolver.resolve("what about it?", empty_session)
    assert r_vague.clarifying_question is not None
    assert r_vague.confidence < 0.5


def test_llm_rewrite_strategy_uses_separate_prompt() -> None:
    backend = MockBackend(responses=["How many customers from Germany are there?"])
    resolver = FollowUpResolver(strategy="llm_rewrite", backend=backend)
    session = ConversationSession(db_id="chinook")
    session.record_turn("Show customers from Germany", "Show customers from Germany", "SELECT 1;")

    res = resolver.resolve("how many are there?", session)
    assert res.standalone_question == "How many customers from Germany are there?"
    assert res.strategy == "llm_rewrite"


def test_scripted_repl_followup_conversation_and_clear(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "shop.sqlite"
    conn = sqlite3.connect(db_file)
    conn.execute(
        "CREATE TABLE Customer (CustomerId INT PRIMARY KEY, FirstName TEXT, Country TEXT);"
    )
    conn.execute("INSERT INTO Customer VALUES (1, 'Hannah', 'Germany'), (2, 'Max', 'Germany');")
    conn.execute("CREATE TABLE Invoice (InvoiceId INT PRIMARY KEY, CustomerId INT, Total REAL);")
    conn.execute("INSERT INTO Invoice VALUES (10, 1, 9.99), (11, 2, 2.50);")
    conn.commit()
    conn.close()

    resolved = resolve_database(str(db_file))
    svc = Text2SQLService(backend_name="mock", db_base_dir=str(tmp_path))
    svc.db_registry.register_db_file(str(resolved.path), db_id=resolved.db_id)

    seen_questions: List[str] = []

    def fake_gen(prompts):
        user_msg = prompts[0][-1]["content"]
        seen_questions.append(user_msg)
        if "with an invoice over 5" in user_msg:
            return [
                {
                    "text": "SELECT COUNT(*) FROM Customer AS T1 JOIN Invoice AS T2 ON T1.CustomerId = T2.CustomerId WHERE T1.Country = 'Germany' AND T2.Total > 5;",
                    "latency_ms": 1.0,
                    "tokens": 10,
                }
            ]
        if "How many" in user_msg:
            return [
                {
                    "text": "SELECT COUNT(*) FROM Customer WHERE Country = 'Germany';",
                    "latency_ms": 1.0,
                    "tokens": 5,
                }
            ]
        return [
            {
                "text": "SELECT FirstName FROM Customer WHERE Country = 'Germany';",
                "latency_ms": 1.0,
                "tokens": 5,
            }
        ]

    monkeypatch.setattr(svc.backend, "generate", fake_gen)

    commands = iter(
        [
            "Show customers from Germany",
            "how many are there?",
            "only those with an invoice over 5",
            "/clear",
            "how many are there?",  # After /clear, should ask clarifying question instead of using Germany!
            "/exit",
        ]
    )
    outputs: List[str] = []
    run_interactive_repl(
        svc=svc,
        resolved_db=resolved,
        input_fn=lambda prompt: next(commands),
        print_fn=outputs.append,
    )
    transcript = "\n".join(outputs)
    assert "Interpreting as: How many customers from Germany are there?" in transcript
    assert (
        "Interpreting as: How many customers from Germany with an invoice over 5 are there?"
        in transcript
    )
    assert "Conversation history cleared." in transcript
    assert "Clarification needed:" in transcript
    assert len(seen_questions) == 3


def test_prior_sql_default_strategy_preserves_clean_display() -> None:
    resolver = FollowUpResolver()
    assert resolver.strategy_name == "prior_sql"
    session = ConversationSession(db_id="chinook")
    session.record_turn(
        "Show customers from Germany",
        "Show customers from Germany",
        "SELECT FirstName, LastName FROM Customer WHERE Country = 'Germany';",
    )
    res = resolver.resolve("how many are there?", session)
    assert res.display_question == "How many customers from Germany are there?"
    assert "previous query was" in res.standalone_question


def test_followups_chinook_dataset_all_gold_sql_execute() -> None:
    dataset_path = Path("tests/data/followups_chinook.json")
    assert dataset_path.exists()
    items = json.loads(dataset_path.read_text(encoding="utf-8"))
    assert len(items) >= 40

    db_path = "db/seeds/chinook.sqlite"
    for item in items:
        ok, rows, err = execute_sql_query(db_path, item["gold_sql"])
        assert ok, f"Gold SQL failed for {item['id']}: {err} | {item['gold_sql']}"
