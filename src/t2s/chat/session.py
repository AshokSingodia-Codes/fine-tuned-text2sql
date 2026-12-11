"""Bounded conversation session memory (keeps last N=5 turns)."""

from dataclasses import dataclass, field
from typing import Any, List, Optional


@dataclass
class ConversationTurn:
    """Single resolved query turn kept in session memory."""

    question: str
    standalone_question: str
    sql: str
    columns: List[str] = field(default_factory=list)
    row_count: int = 0
    sample_rows: List[List[Any]] = field(default_factory=list)


class ConversationSession:
    """Maintains up to `max_turns` recent turns for a connected database."""

    def __init__(self, db_id: str, max_turns: int = 5) -> None:
        self.db_id = db_id
        self.max_turns = max(1, max_turns)
        self.turns: List[ConversationTurn] = []

    def switch_db(self, new_db_id: str) -> None:
        """Reset session state if the active database changes."""
        if new_db_id != self.db_id:
            self.reset(db_id=new_db_id)

    def reset(self, db_id: Optional[str] = None) -> None:
        """Clear all stored conversation turns."""
        self.turns.clear()
        if db_id is not None:
            self.db_id = db_id

    @property
    def last_turn(self) -> Optional[ConversationTurn]:
        """Return the most recent turn, or None if empty."""
        return self.turns[-1] if self.turns else None

    def record_turn(
        self,
        question: str,
        standalone_question: str,
        sql: str,
        columns: Optional[List[str]] = None,
        rows: Optional[List[List[Any]]] = None,
        row_count: int = 0,
    ) -> ConversationTurn:
        """Store a turn keeping at most the first 3 rows and bounding history to max_turns."""
        sample_rows = [list(r) for r in (rows or [])[:3]]
        turn = ConversationTurn(
            question=question,
            standalone_question=standalone_question,
            sql=sql,
            columns=list(columns or []),
            row_count=row_count,
            sample_rows=sample_rows,
        )
        self.turns.append(turn)
        if len(self.turns) > self.max_turns:
            self.turns = self.turns[-self.max_turns :]
        return turn
