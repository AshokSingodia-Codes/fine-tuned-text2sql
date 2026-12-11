"""Follow-up resolution strategies for turning multi-turn queries into standalone questions."""

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, List, Optional

from t2s.chat.session import ConversationSession

_REWRITE_SYSTEM_PROMPT = (
    "Rewrite the user's latest follow-up question into a single, self-contained English question "
    "for querying a database, using the conversation context. Output only the rewritten English question."
)

_COUNT_FOLLOWUP_RE = re.compile(
    r"^(?:how many(?: of (?:them|those|these))?(?: are there)?|count(?: them| those)?|total count)\??$",
    re.IGNORECASE,
)
_SORT_FOLLOWUP_RE = re.compile(
    r"^(?:now\s+)?(?:sort|order)(?:\s+(?:them|those|it|results))?\s+by\s+(.+?)\??$",
    re.IGNORECASE,
)
_TOP_N_RE = re.compile(
    r"^(?:just\s+(?:the\s+)?)?(?:top|first)\s+(\d+)(?:\s+instead|\s+only)?\??$",
    re.IGNORECASE,
)
_ONLY_FILTER_RE = re.compile(
    r"^(?:only\s+(?:those|them|ones|records)?\s*|those\s+|and\s+only\s+)(.+?)\??$",
    re.IGNORECASE,
)
_PREPOSITION_FILTER_RE = re.compile(
    r"^(?:with|who|whose|where|having|without|above|below|over|under|greater than|less than)\s+(.+?)\??$",
    re.IGNORECASE,
)
_WHAT_ABOUT_RE = re.compile(
    r"^(?:what|how)\s+about\s+(.+?)\??$",
    re.IGNORECASE,
)
_AND_FOR_RE = re.compile(
    r"^(?:and\s+(?:for|in|from)|for)\s+(.+?)\??$",
    re.IGNORECASE,
)
_THEIR_ATTR_RE = re.compile(
    r"^(?:what (?:are|is) |show (?:me )?|list |get )?their\s+(.+?)\??$",
    re.IGNORECASE,
)
_PRONOUN_RE = re.compile(r"\b(they|them|their|theirs|those|these|it|its|there)\b", re.IGNORECASE)
_VAGUE_BARE_RE = re.compile(
    r"^(?:what about (?:it|that|them|those)|show (?:that|it|them)|those|them|more|same)\??$",
    re.IGNORECASE,
)


@dataclass
class ResolutionResult:
    """Output from a follow-up resolution strategy."""

    standalone_question: str
    is_followup: bool
    confidence: float
    clarifying_question: Optional[str] = None
    strategy: str = "rule_based"
    display_question: Optional[str] = None


class FollowUpStrategy(ABC):
    """Strategy interface for resolving conversational follow-ups before SQL generation."""

    name: str = "base"

    @abstractmethod
    def resolve(self, question: str, session: ConversationSession) -> ResolutionResult:
        """Convert `question` into a standalone question using `session`."""


def _extract_subject_phrase(standalone: str) -> str:
    """Extract core noun/filter phrase from a standalone English question."""
    text = re.sub(
        r"\s*\(Context:\s*previous query was.*?\)\s*$", "", standalone, flags=re.IGNORECASE
    )
    text = text.strip().rstrip("?!.")
    text = re.sub(
        r"^(?:show me all|show all|show me|show|list all|list|find all|find|get all|get|what are the|what are)\s+",
        "",
        text,
        flags=re.IGNORECASE,
    )
    m_how_many = re.match(r"^how many\s+(.+?)(?:\s+are there)?$", text, flags=re.IGNORECASE)
    if m_how_many:
        text = m_how_many.group(1)
    return text.strip()


def _replace_trailing_scope(prior: str, replacement: str) -> Optional[str]:
    """Replace the trailing filter value (e.g., 'from Germany' -> 'from Brazil')."""
    clean_prior = prior.strip().rstrip("?!.")
    clean_rep = replacement.strip()
    m = re.search(
        r"\b(from|in|by|for)\s+([A-Za-z0-9_'\-/\s]+?)(?:\s+(playlist|genre))?$",
        clean_prior,
        re.IGNORECASE,
    )
    if not m:
        return None
    prep = m.group(1)
    trailing_noun = f" {m.group(3)}" if m.group(3) else ""
    if re.match(r"^(?:from|in|by|for)\b", clean_rep, re.IGNORECASE):
        return clean_prior[: m.start()] + clean_rep + trailing_noun + "?"
    return clean_prior[: m.start()] + f"{prep} {clean_rep}{trailing_noun}?"


def _looks_like_followup(q: str) -> bool:
    stripped = q.strip()
    if (
        _COUNT_FOLLOWUP_RE.match(stripped)
        or _SORT_FOLLOWUP_RE.match(stripped)
        or _TOP_N_RE.match(stripped)
        or _ONLY_FILTER_RE.match(stripped)
        or _PREPOSITION_FILTER_RE.match(stripped)
        or _WHAT_ABOUT_RE.match(stripped)
        or _AND_FOR_RE.match(stripped)
        or _THEIR_ATTR_RE.match(stripped)
        or _VAGUE_BARE_RE.match(stripped)
    ):
        return True
    return bool(_PRONOUN_RE.search(stripped))


class RuleBasedFollowUpResolver(FollowUpStrategy):
    """Deterministic template-based follow-up resolver (default strategy)."""

    name = "rule_based"

    def resolve(self, question: str, session: ConversationSession) -> ResolutionResult:
        q = (question or "").strip()
        if not q:
            return ResolutionResult(
                standalone_question="",
                is_followup=False,
                confidence=0.0,
                clarifying_question="Please enter a question about your database.",
                strategy=self.name,
            )

        last_turn = session.last_turn

        # Bare pronouns / ellipsis with no prior context -> clarify instead of guessing
        if last_turn is None:
            if _VAGUE_BARE_RE.match(q) or _COUNT_FOLLOWUP_RE.match(q) or _ONLY_FILTER_RE.match(q):
                return ResolutionResult(
                    standalone_question=q,
                    is_followup=True,
                    confidence=0.2,
                    clarifying_question=(
                        "There is no earlier question in this session. Which table or records are you asking about?"
                    ),
                    strategy=self.name,
                )
            return ResolutionResult(
                standalone_question=q,
                is_followup=False,
                confidence=1.0,
                strategy=self.name,
            )

        # Vague ambiguous reference even with prior turns
        if _VAGUE_BARE_RE.match(q):
            return ResolutionResult(
                standalone_question=q,
                is_followup=True,
                confidence=0.3,
                clarifying_question=(
                    f"What change or detail would you like relative to '{last_turn.standalone_question}'?"
                ),
                strategy=self.name,
            )

        prior = last_turn.standalone_question
        subject = _extract_subject_phrase(prior)
        prior_is_count = bool(re.match(r"^(?:how many|count)\b", prior.strip(), re.IGNORECASE))

        # 1. "how many are there?" / "how many of them?"
        if _COUNT_FOLLOWUP_RE.match(q):
            standalone = f"How many {subject} are there?"
            return ResolutionResult(
                standalone, is_followup=True, confidence=0.95, strategy=self.name
            )

        # 2. "what about <X>?" / "how about <X>?"
        m_what = _WHAT_ABOUT_RE.match(q)
        if m_what:
            target = m_what.group(1).strip()
            if _PRONOUN_RE.fullmatch(target):
                return ResolutionResult(
                    standalone_question=q,
                    is_followup=True,
                    confidence=0.3,
                    clarifying_question="What specific value or group do you want to compare next?",
                    strategy=self.name,
                )
            replaced = _replace_trailing_scope(prior, target)
            standalone = replaced if replaced else f"{prior.rstrip('?')} for {target}?"
            return ResolutionResult(
                standalone, is_followup=True, confidence=0.9, strategy=self.name
            )

        # 3. "only those with an invoice over 5" / "only from USA"
        m_only = _ONLY_FILTER_RE.match(q)
        if m_only:
            cond = m_only.group(1).strip()
            if prior_is_count:
                standalone = f"How many {subject} {cond} are there?"
            else:
                standalone = f"Show {subject} {cond}"
            return ResolutionResult(
                standalone, is_followup=True, confidence=0.92, strategy=self.name
            )

        # 4. "with an invoice over 5" / "where country is USA"
        m_prep = _PREPOSITION_FILTER_RE.match(q)
        if m_prep and len(q.split()) <= 10:
            standalone = f"{prior.rstrip('?')} {q.rstrip('?')}"
            return ResolutionResult(
                standalone, is_followup=True, confidence=0.88, strategy=self.name
            )

        # 5. "now sort by name" / "order by price desc"
        m_sort = _SORT_FOLLOWUP_RE.match(q)
        if m_sort:
            sort_expr = m_sort.group(1).strip()
            base = f"Show {subject}" if prior_is_count else prior.rstrip("?")
            standalone = f"{base}, sorted by {sort_expr}"
            return ResolutionResult(
                standalone, is_followup=True, confidence=0.93, strategy=self.name
            )

        # 6. "top 5 instead" / "just the top 3"
        m_top = _TOP_N_RE.match(q)
        if m_top:
            n_val = m_top.group(1)
            cleaned_subject = re.sub(r"^(?:top|first)\s+\d+\s+", "", subject, flags=re.IGNORECASE)
            standalone = f"Show the top {n_val} {cleaned_subject}"
            return ResolutionResult(
                standalone, is_followup=True, confidence=0.93, strategy=self.name
            )

        # 7. "and for 2023" / "for Brazil"
        m_and = _AND_FOR_RE.match(q)
        if m_and:
            target = m_and.group(1).strip()
            replaced = _replace_trailing_scope(prior, target)
            standalone = replaced if replaced else f"{prior.rstrip('?')} for {target}?"
            return ResolutionResult(
                standalone, is_followup=True, confidence=0.88, strategy=self.name
            )

        # 8. "what are their emails?" / "show their names"
        m_attr = _THEIR_ATTR_RE.match(q)
        if m_attr:
            attr = m_attr.group(1).strip()
            standalone = f"What are the {attr} of {subject}?"
            return ResolutionResult(
                standalone, is_followup=True, confidence=0.9, strategy=self.name
            )

        # 9. General pronoun sentence referencing prior subject
        if _PRONOUN_RE.search(q):
            replaced_q = re.sub(
                r"\b(?:of\s+)?(?:them|those|these)\b",
                subject,
                q,
                count=1,
                flags=re.IGNORECASE,
            )
            if replaced_q != q:
                return ResolutionResult(
                    replaced_q, is_followup=True, confidence=0.78, strategy=self.name
                )
            standalone = f"{q.rstrip('?')} (for {subject})"
            return ResolutionResult(
                standalone, is_followup=True, confidence=0.72, strategy=self.name
            )

        # Standalone non-followup question
        return ResolutionResult(
            standalone_question=q,
            is_followup=False,
            confidence=1.0,
            strategy=self.name,
        )


class LLMRewriteFollowUpResolver(FollowUpStrategy):
    """Optional backend-based question rewriter using a separate rewrite system prompt."""

    name = "llm_rewrite"

    def __init__(self, backend: Any) -> None:
        self.backend = backend
        self._rule_fallback = RuleBasedFollowUpResolver()

    def resolve(self, question: str, session: ConversationSession) -> ResolutionResult:
        q = (question or "").strip()
        if session.last_turn is None or not _looks_like_followup(q):
            return self._rule_fallback.resolve(q, session)

        history_lines: List[str] = []
        for idx, turn in enumerate(session.turns[-3:], 1):
            history_lines.append(f"Turn {idx} question: {turn.standalone_question}")
        user_msg = (
            "\n".join(history_lines)
            + f"\nLatest follow-up: {q}\nRewritten standalone English question:"
        )
        msgs = [
            {"role": "system", "content": _REWRITE_SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ]
        try:
            out = self.backend.generate([msgs])[0]
            rewritten = (out.get("text", "") if isinstance(out, dict) else str(out)).strip()
            rewritten = rewritten.splitlines()[0].strip() if rewritten else q
            # If the SQL-tuned model emitted raw SQL instead of English, flag as low-quality/use rule fallback check
            if not rewritten:
                rewritten = q
            return ResolutionResult(
                standalone_question=rewritten,
                is_followup=True,
                confidence=0.8,
                strategy=self.name,
            )
        except Exception:
            return self._rule_fallback.resolve(q, session)


class PriorSQLPromptFollowUpResolver(FollowUpStrategy):
    """Experimental strategy including prior SQL snippet inside the standalone English question."""

    name = "prior_sql"

    def __init__(self) -> None:
        self._rule = RuleBasedFollowUpResolver()

    def resolve(self, question: str, session: ConversationSession) -> ResolutionResult:
        q = (question or "").strip()
        if session.last_turn is None or not _looks_like_followup(q):
            return self._rule.resolve(q, session)
        base = self._rule.resolve(q, session)
        if base.clarifying_question:
            return base
        augmented = (
            f"{base.standalone_question} "
            f"(Context: previous query was `{session.last_turn.sql.strip()}`)"
        )
        return ResolutionResult(
            standalone_question=augmented,
            is_followup=True,
            confidence=base.confidence,
            strategy=self.name,
            display_question=base.standalone_question,
        )


class FollowUpResolver:
    """Facade selecting and running a follow-up resolution strategy."""

    def __init__(self, strategy: str = "prior_sql", backend: Any = None) -> None:
        self.strategy_name = strategy
        if strategy == "rule_based":
            self._strategy: FollowUpStrategy = RuleBasedFollowUpResolver()
        elif strategy == "llm_rewrite":
            if backend is None:
                raise ValueError("llm_rewrite strategy requires an inference backend")
            self._strategy = LLMRewriteFollowUpResolver(backend=backend)
        elif strategy == "prior_sql":
            self._strategy = PriorSQLPromptFollowUpResolver()
        else:
            raise ValueError(f"Unsupported follow-up strategy: {strategy}")

    def resolve(self, question: str, session: ConversationSession) -> ResolutionResult:
        return self._strategy.resolve(question, session)
