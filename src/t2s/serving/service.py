"""Service orchestration for text-to-SQL query processing with Consensus Voting and Self-Correction."""

import os
import time
import uuid
from typing import Any, Dict, List, Optional

from t2s.data.prompts import build_prompt_messages
from t2s.db.adapters.base import DatabaseAdapter
from t2s.db.adapters.sql_transpile import transpile_sqlite_to_dialect, validate_sql_for_dialect
from t2s.db.adapters.sqlite_adapter import SQLiteAdapter
from t2s.db.pruning import DEFAULT_SCHEMA_TOKEN_BUDGET, estimate_tokens
from t2s.gen.backends import (
    BackendLoadError,
    OpenAICompatBackend,
    get_backend,
    redact_secret,
)
from t2s.gen.postprocess import extract_sql
from t2s.safety.executor import SafeSQLExecutor
from t2s.safety.policy import SafetyPolicy
from t2s.safety.validator import SQLValidator
from t2s.service.self_correct import SelfCorrectionRunner, sanitize_attempt_status
from t2s.service.voting import ConsensusVoter
from t2s.serving.dbs import DatabaseRegistry
from t2s.serving.sensitive import find_sensitive_columns_in_sql, strip_sensitive_columns_from_ddl


class Text2SQLService:
    """Orchestrates schema extraction, LLM inference, safety validation, and execution."""

    def __init__(
        self,
        backend_name: str = "auto",
        model_path: Optional[str] = None,
        db_base_dir: str = "data/raw/spider/database",
    ) -> None:
        self.db_registry = DatabaseRegistry(db_base_dir=db_base_dir)
        self.policy = SafetyPolicy.load()
        self.validator = SQLValidator(self.policy)
        self.executor = SafeSQLExecutor(
            timeout_seconds=self.policy.timeout_seconds,
            max_rows=self.policy.max_row_limit,
        )
        self.self_corrector = SelfCorrectionRunner(
            validator=self.validator,
            executor=self.executor,
            max_retries=2,
        )
        self.consensus_voter = ConsensusVoter(
            validator=self.validator,
            executor=self.executor,
            per_candidate_timeout_seconds=self.policy.timeout_seconds,
            total_budget_seconds=15.0,
            max_concurrent=4,
        )
        self.backend_name = backend_name
        self.is_mock = backend_name == "mock"
        try:
            backend_kwargs: Dict[str, Any] = {
                "model_name": model_path or "Qwen/Qwen2.5-Coder-3B-Instruct",
                "model_path": model_path,
            }
            if backend_name == "openai_compat":
                backend_kwargs["api_base"] = os.getenv(
                    "OPENAI_API_BASE", "http://localhost:8001/v1"
                )
                backend_kwargs["model"] = os.getenv("OPENAI_MODEL", model_path or "default")
                backend_kwargs["api_key"] = os.getenv("OPENAI_API_KEY", "")
                backend_kwargs["timeout"] = float(os.getenv("OPENAI_TIMEOUT", "30.0"))
            self.backend = get_backend(backend_name, **backend_kwargs)
        except BackendLoadError:
            raise
        except Exception as exc:
            safe_err = redact_secret(str(exc), os.getenv("OPENAI_API_KEY", ""))
            raise BackendLoadError(
                f"Failed to initialize inference backend '{backend_name}': {safe_err}"
            ) from exc

    def is_upstream_ready(self) -> bool:
        """Return True if the active backend (or upstream openai_compat server) is ready."""
        if isinstance(self.backend, OpenAICompatBackend):
            return self.backend.health_check()
        return self.backend is not None

    def process_query(
        self,
        db_id: str,
        question: str,
        include_sample_rows: bool = False,
        enable_consensus: bool = False,
        n_samples: int = 5,
    ) -> Dict[str, Any]:
        """Translate a natural language question to SQL, validate, and execute read-only."""
        adapter = self.db_registry.get_adapter(db_id)
        if adapter is not None:
            if isinstance(adapter, SQLiteAdapter):
                self.db_registry.register_db_file(str(adapter.db_path), db_id=db_id)
            else:
                return self.process_query_with_adapter(
                    adapter=adapter,
                    question=question,
                    include_sample_rows=include_sample_rows,
                    enable_consensus=enable_consensus,
                    n_samples=n_samples,
                )

        if enable_consensus and n_samples > 1:
            return self.process_query_consensus(
                db_id=db_id,
                question=question,
                include_sample_rows=include_sample_rows,
                n_samples=n_samples,
            )

        request_id = str(uuid.uuid4())
        start_time = time.perf_counter()

        timings: Dict[str, float] = {}

        # 1. Fetch schema DDL (prune wide schemas > 1,200 tokens while preserving small schemas byte-identically)
        t0 = time.perf_counter()
        db_path_obj = self.db_registry.get_db_path(db_id)
        if not db_path_obj:
            raise FileNotFoundError(f"Database '{db_id}' not found")
        db_path = str(db_path_obj)
        schema_ddl = self.db_registry.get_schema_ddl(db_id, include_sample_rows=include_sample_rows)
        pruned_tables: List[str] = []
        if estimate_tokens(schema_ddl) > DEFAULT_SCHEMA_TOKEN_BUDGET:
            sqlite_adapter = SQLiteAdapter(db_path_obj, db_id=db_id, policy=self.policy)
            schema_ddl, pruned_tables = sqlite_adapter.render_sqlite_ddl(
                question=question,
                include_sample_rows=include_sample_rows,
            )
        timings["schema_fetch_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

        # 2. Optional schema enrichment (FK hints, dialect note, local-only low-cardinality samples)
        if os.getenv("T2S_ENRICH_SCHEMA", "false").strip().lower() == "true":
            from t2s.db.enrichment import enrich_schema_ddl

            is_local = not isinstance(self.backend, OpenAICompatBackend)
            sqlite_adapter = SQLiteAdapter(db_path_obj, db_id=db_id, policy=self.policy)
            schema_ddl = enrich_schema_ddl(
                schema_ddl,
                schema_model=sqlite_adapter.introspect_schema(),
                sqlite_path=db_path_obj,
                dialect="sqlite",
                include_samples=include_sample_rows,
                is_local_model=is_local,
            )

        # 2.5 Strip admin-tagged & default sensitive columns from schema DDL before LLM prompt
        extra_sens = getattr(self, "_sensitive_columns_by_db", {}).get(db_id)
        schema_ddl = strip_sensitive_columns_from_ddl(schema_ddl, extra_sensitive=extra_sens)

        # 3. Build prompt (keeps SYSTEM_PROMPT and build_prompt_messages unchanged)
        prompt_msgs = build_prompt_messages(schema_ddl, question)

        # 3. Model inference
        t1 = time.perf_counter()
        gen_output = self.backend.generate([prompt_msgs])[0]
        timings["inference_ms"] = round((time.perf_counter() - t1) * 1000.0, 2)

        raw_sql = gen_output.get("text", "") if isinstance(gen_output, dict) else str(gen_output)
        clean_sql = extract_sql(raw_sql)

        sens_hits = find_sensitive_columns_in_sql(
            clean_sql, dialect="sqlite", extra_sensitive=extra_sens
        )
        if sens_hits:
            timings["total_ms"] = round((time.perf_counter() - start_time) * 1000.0, 2)
            return {
                "request_id": request_id,
                "db_id": db_id,
                "question": question,
                "sql": clean_sql,
                "allowed": False,
                "reasons": [f"Blocked access to sensitive column(s): {', '.join(sens_hits)}"],
                "attempts": [{"attempt_index": 0, "sql": clean_sql, "status": "blocked_by_policy"}],
                "columns": [],
                "rows": [],
                "row_count": 0,
                "truncated": False,
                "retried": False,
                "consensus_score": None,
                "timings_ms": timings,
                "model_version": "Qwen2.5-Coder-3B-QLoRA",
                "pruned_tables": pruned_tables,
            }

        def generate_repair(msgs: List[Dict[str, str]]) -> str:
            res = self.backend.generate([msgs])[0]
            return res.get("text", "") if isinstance(res, dict) else str(res)

        t_corr = time.perf_counter()
        corr_res = self.self_corrector.run(
            db_path=db_path,
            initial_sql=clean_sql,
            generate_fn=generate_repair,
            base_prompt_messages=prompt_msgs,
        )
        timings["self_correction_ms"] = round((time.perf_counter() - t_corr) * 1000.0, 2)
        timings["total_ms"] = round((time.perf_counter() - start_time) * 1000.0, 2)

        client_attempts = [
            {"attempt_index": att.attempt_index, "sql": att.sql, "status": att.status}
            for att in corr_res.attempts
        ]

        if not corr_res.allowed:
            return {
                "request_id": request_id,
                "db_id": db_id,
                "question": question,
                "sql": corr_res.final_sql,
                "allowed": False,
                "reasons": corr_res.verdict.reasons,
                "attempts": client_attempts,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "truncated": False,
                "retried": corr_res.retried,
                "consensus_score": None,
                "timings_ms": timings,
                "model_version": "Qwen2.5-Coder-3B-QLoRA",
                "pruned_tables": pruned_tables,
            }

        exec_res = corr_res.exec_res
        columns = exec_res.columns if exec_res else []
        rows = [list(r) for r in exec_res.rows] if exec_res else []
        row_count = exec_res.row_count if exec_res else 0
        truncated = exec_res.truncated if exec_res else False

        return {
            "request_id": request_id,
            "db_id": db_id,
            "question": question,
            "sql": corr_res.final_sql,
            "allowed": True,
            "reasons": corr_res.verdict.reasons,
            "attempts": client_attempts,
            "columns": columns,
            "rows": rows,
            "row_count": row_count,
            "truncated": truncated,
            "retried": corr_res.retried,
            "consensus_score": None,
            "timings_ms": timings,
            "model_version": "Qwen2.5-Coder-3B-QLoRA",
            "pruned_tables": pruned_tables,
        }

    def process_query_with_adapter(
        self,
        adapter: DatabaseAdapter,
        question: str,
        include_sample_rows: bool = False,
        enable_consensus: bool = False,
        n_samples: int = 5,
    ) -> Dict[str, Any]:
        """Execute a plain-English query against any DatabaseAdapter (SQLite/Postgres/MySQL)."""
        if isinstance(adapter, SQLiteAdapter):
            self.db_registry.register_db_file(str(adapter.db_path), db_id=adapter.db_id)
            return self.process_query(
                db_id=adapter.db_id,
                question=question,
                include_sample_rows=include_sample_rows,
                enable_consensus=enable_consensus,
                n_samples=n_samples,
            )

        request_id = str(uuid.uuid4())
        start_time = time.perf_counter()
        timings: Dict[str, float] = {}

        t0 = time.perf_counter()
        schema_model = adapter.introspect_schema()
        schema_ddl, pruned_tables = adapter.render_sqlite_ddl(question=question)
        timings["schema_fetch_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

        prompt_msgs = build_prompt_messages(schema_ddl, question)

        t1 = time.perf_counter()
        gen_output = self.backend.generate([prompt_msgs])[0]
        timings["inference_ms"] = round((time.perf_counter() - t1) * 1000.0, 2)

        raw_sql = gen_output.get("text", "") if isinstance(gen_output, dict) else str(gen_output)
        sqlite_sql = extract_sql(raw_sql)

        try:
            target_sql = transpile_sqlite_to_dialect(
                sqlite_sql, target_dialect=adapter.dialect, schema=schema_model
            )
        except Exception as exc:
            timings["total_ms"] = round((time.perf_counter() - start_time) * 1000.0, 2)
            return {
                "request_id": request_id,
                "db_id": adapter.db_id,
                "dialect": adapter.dialect,
                "question": question,
                "sql": sqlite_sql,
                "sqlite_sql": sqlite_sql,
                "allowed": False,
                "reasons": [f"Dialect transpilation error: {exc}"],
                "attempts": [
                    {"attempt_index": 0, "sql": sqlite_sql, "status": "exec_error:syntax_error"}
                ],
                "columns": [],
                "rows": [],
                "row_count": 0,
                "truncated": False,
                "retried": False,
                "consensus_score": None,
                "timings_ms": timings,
                "model_version": "Qwen2.5-Coder-3B-QLoRA",
                "pruned_tables": pruned_tables,
            }

        verdict = validate_sql_for_dialect(target_sql, dialect=adapter.dialect, policy=self.policy)
        if not verdict.allowed:
            timings["total_ms"] = round((time.perf_counter() - start_time) * 1000.0, 2)
            return {
                "request_id": request_id,
                "db_id": adapter.db_id,
                "dialect": adapter.dialect,
                "question": question,
                "sql": target_sql,
                "sqlite_sql": sqlite_sql,
                "allowed": False,
                "reasons": verdict.reasons,
                "attempts": [
                    {"attempt_index": 0, "sql": target_sql, "status": "blocked_by_policy"}
                ],
                "columns": [],
                "rows": [],
                "row_count": 0,
                "truncated": False,
                "retried": False,
                "consensus_score": None,
                "timings_ms": timings,
                "model_version": "Qwen2.5-Coder-3B-QLoRA",
                "pruned_tables": pruned_tables,
            }

        exec_res = adapter.execute_read(
            verdict.rewritten_sql,
            timeout_seconds=self.policy.timeout_seconds,
            max_rows=self.policy.max_row_limit,
        )
        timings["total_ms"] = round((time.perf_counter() - start_time) * 1000.0, 2)
        status = sanitize_attempt_status(True, exec_res.success, exec_res.error)
        return {
            "request_id": request_id,
            "db_id": adapter.db_id,
            "dialect": adapter.dialect,
            "question": question,
            "sql": verdict.rewritten_sql,
            "sqlite_sql": sqlite_sql,
            "allowed": True,
            "reasons": [] if exec_res.success else [exec_res.error or "Execution error"],
            "attempts": [{"attempt_index": 0, "sql": verdict.rewritten_sql, "status": status}],
            "columns": exec_res.columns if exec_res.success else [],
            "rows": [list(r) for r in exec_res.rows] if exec_res.success else [],
            "row_count": exec_res.row_count if exec_res.success else 0,
            "truncated": exec_res.truncated if exec_res.success else False,
            "retried": False,
            "consensus_score": None,
            "timings_ms": timings,
            "model_version": "Qwen2.5-Coder-3B-QLoRA",
            "pruned_tables": pruned_tables,
        }

    def process_query_consensus(
        self,
        db_id: str,
        question: str,
        include_sample_rows: bool = False,
        n_samples: int = 5,
    ) -> Dict[str, Any]:
        """Execution-Guided Self-Correction with Majority Voting (Consensus Decoding)."""
        request_id = str(uuid.uuid4())
        start_time = time.perf_counter()
        timings: Dict[str, float] = {}

        t0 = time.perf_counter()
        schema_ddl = self.db_registry.get_schema_ddl(db_id, include_sample_rows=include_sample_rows)
        timings["schema_fetch_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

        prompt_msgs = build_prompt_messages(schema_ddl, question)
        prompt_list = [prompt_msgs] * n_samples

        t1 = time.perf_counter()
        gen_outputs = self.backend.generate(prompt_list)
        timings["inference_ms"] = round((time.perf_counter() - t1) * 1000.0, 2)

        db_path_obj = self.db_registry.get_db_path(db_id)
        if not db_path_obj:
            raise FileNotFoundError(f"Database '{db_id}' not found")
        db_path = str(db_path_obj)

        candidate_sqls = []
        for out in gen_outputs:
            raw_sql = out.get("text", "") if isinstance(out, dict) else str(out)
            candidate_sqls.append(extract_sql(raw_sql))

        t_vote = time.perf_counter()
        vote_res = self.consensus_voter.select_best_candidate(
            db_path=db_path,
            candidate_sqls=candidate_sqls,
        )
        timings["voting_execution_ms"] = round((time.perf_counter() - t_vote) * 1000.0, 2)
        timings["total_ms"] = round((time.perf_counter() - start_time) * 1000.0, 2)

        client_attempts = []
        for c in vote_res.candidates:
            err = c.exec_res.error if c.exec_res and not c.exec_res.success else None
            status = sanitize_attempt_status(
                c.verdict.allowed, bool(c.exec_res and c.exec_res.success), err
            )
            client_attempts.append({"attempt_index": c.index, "sql": c.sql, "status": status})

        if not vote_res.winner_verdict.allowed:
            return {
                "request_id": request_id,
                "db_id": db_id,
                "question": question,
                "sql": vote_res.winner_sql,
                "allowed": False,
                "reasons": vote_res.winner_verdict.reasons,
                "attempts": client_attempts,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "truncated": False,
                "retried": False,
                "consensus_score": vote_res.consensus_score,
                "timings_ms": timings,
                "model_version": "Qwen2.5-Coder-3B-QLoRA",
            }

        exec_res = vote_res.winner_exec_res
        columns = exec_res.columns if exec_res else []
        rows = [list(r) for r in exec_res.rows] if exec_res else []
        row_count = exec_res.row_count if exec_res else 0
        truncated = exec_res.truncated if exec_res else False

        return {
            "request_id": request_id,
            "db_id": db_id,
            "question": question,
            "sql": vote_res.winner_sql,
            "allowed": True,
            "reasons": vote_res.winner_verdict.reasons,
            "attempts": client_attempts,
            "columns": columns,
            "rows": rows,
            "row_count": row_count,
            "truncated": truncated,
            "retried": False,
            "consensus_score": vote_res.consensus_score,
            "timings_ms": timings,
            "model_version": "Qwen2.5-Coder-3B-QLoRA",
        }
