#!/usr/bin/env python3
"""Evaluate Phase 3 follow-up resolution strategies on tests/data/followups_chinook.json."""

import argparse
import datetime
import json
import random
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

from t2s.chat.followup import FollowUpResolver
from t2s.chat.session import ConversationSession
from t2s.data.schema import get_sqlite_schema_ddl
from t2s.eval.exec_eval import compare_query_results, execute_sql_query
from t2s.gen.backends import get_backend
from t2s.gen.model_resolver import resolve_model_path
from t2s.gen.postprocess import extract_sql
from t2s.prompts import build_prompt_messages

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def get_git_commit() -> str:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        return res.stdout.strip()
    except Exception:
        return "unknown_commit"


def evaluate_strategy(
    strategy_name: str,
    dataset: List[Dict[str, Any]],
    backend: Any,
    db_path: str,
    schema_ddl: str,
    seed: int,
    backend_name: str,
    model_label: str,
) -> Dict[str, Any]:
    """Run all follow-up pairs through `strategy_name` and measure Execution Accuracy."""
    resolver = FollowUpResolver(
        strategy=strategy_name,
        backend=backend if strategy_name == "llm_rewrite" else None,
    )

    ex_correct = 0
    valid_sql_count = 0
    exact_rewrite_count = 0
    results: List[Dict[str, Any]] = []
    t_start = time.perf_counter()

    # Resolve all standalone questions first so SQL generation keeps DDL KV cache hot
    resolved_questions: List[str] = []
    for idx, item in enumerate(dataset, 1):
        session = ConversationSession(db_id="chinook", max_turns=5)
        for ctx in item["context_turns"]:
            q_txt = ctx["question"]
            sq = ctx.get("standalone_question", q_txt)
            session.record_turn(question=q_txt, standalone_question=sq, sql=ctx["sql"])
        res = resolver.resolve(item["followup_question"], session)
        resolved_questions.append(res.standalone_question)
        if strategy_name == "llm_rewrite" and (idx % 10 == 0 or idx == len(dataset)):
            print(f"  [{strategy_name}] resolved {idx}/{len(dataset)}", flush=True)

    for idx, (item, standalone) in enumerate(zip(dataset, resolved_questions), 1):
        if standalone.strip().lower().rstrip("?") == item["gold_standalone"].strip().lower().rstrip(
            "?"
        ):
            exact_rewrite_count += 1

        prompt_msgs = build_prompt_messages(schema_ddl, standalone)
        t0 = time.perf_counter()
        out = backend.generate([prompt_msgs])[0]
        lat_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        raw_sql = out.get("text", "") if isinstance(out, dict) else str(out)
        pred_sql = extract_sql(raw_sql)

        g_ok, g_rows, g_err = execute_sql_query(db_path, item["gold_sql"])
        p_ok, p_rows, p_err = execute_sql_query(db_path, pred_sql)
        if p_ok:
            valid_sql_count += 1
        ex_match = bool(g_ok and p_ok and compare_query_results(g_rows, p_rows, item["gold_sql"]))
        if ex_match:
            ex_correct += 1

        results.append(
            {
                "id": item["id"],
                "followup_question": item["followup_question"],
                "resolved_standalone": standalone,
                "gold_standalone": item["gold_standalone"],
                "pred_sql": pred_sql,
                "gold_sql": item["gold_sql"],
                "ex_match": ex_match,
                "pred_valid": p_ok,
                "pred_error": p_err,
                "latency_ms": lat_ms,
            }
        )
        if idx % 10 == 0 or idx == len(dataset):
            print(
                f"  [{strategy_name}] SQL evaluated {idx}/{len(dataset)} EX={ex_correct}/{idx}",
                flush=True,
            )

    total = len(dataset)
    payload: Dict[str, Any] = {
        "metadata": {
            "date": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "git_commit_hash": get_git_commit(),
            "model_name": model_label,
            "dataset_split": "followups_chinook",
            "seed": seed,
            "strategy": strategy_name,
            "backend": backend_name,
            "total_cases": total,
        },
        "summary": {
            "total": total,
            "execution_accuracy": round(ex_correct / total, 4) if total else 0.0,
            "ex_correct": ex_correct,
            "valid_sql_rate": round(valid_sql_count / total, 4) if total else 0.0,
            "standalone_exact_match": round(exact_rewrite_count / total, 4) if total else 0.0,
            "total_duration_sec": round(time.perf_counter() - t_start, 2),
        },
        "results": results,
    }
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate Phase 3 follow-up resolution strategies."
    )
    parser.add_argument(
        "--strategy",
        default="rule_based",
        choices=["rule_based", "llm_rewrite", "prior_sql", "all"],
        help="Strategy to evaluate",
    )
    parser.add_argument(
        "--backend",
        default="llama_cpp",
        choices=["llama_cpp", "mock"],
        help="Backend for SQL generation evaluation",
    )
    parser.add_argument("--limit", type=int, default=None, help="Optional subset limit")
    parser.add_argument("--seed", type=int, default=42, help="Reproducibility seed (Rule R2)")
    args = parser.parse_args()

    random.seed(args.seed)
    dataset_path = PROJECT_ROOT / "tests" / "data" / "followups_chinook.json"
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    if args.limit:
        dataset = dataset[: args.limit]

    db_path = str(PROJECT_ROOT / "db" / "seeds" / "chinook.sqlite")
    schema_ddl = get_sqlite_schema_ddl(db_path)

    if args.backend == "mock":
        backend = get_backend("mock")
        model_label = "mock"
    else:
        resolved = resolve_model_path()
        if resolved is None:
            print("ERROR: Local GGUF model not found.", file=sys.stderr)
            return 1
        backend = get_backend("llama_cpp", model_path=str(resolved))
        model_label = str(resolved.name)

    strategies = (
        ["rule_based", "llm_rewrite", "prior_sql"] if args.strategy == "all" else [args.strategy]
    )
    out_dir = PROJECT_ROOT / "results" / ("smoke" if args.backend == "mock" else "")
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    for strat in strategies:
        payload = evaluate_strategy(
            strategy_name=strat,
            dataset=dataset,
            backend=backend,
            db_path=db_path,
            schema_ddl=schema_ddl,
            seed=args.seed,
            backend_name=args.backend,
            model_label=model_label,
        )
        ts_path = out_dir / f"followups_{strat}_{ts}.json"
        ts_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        if args.backend != "mock":
            (out_dir / f"followups_{strat}.json").write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )
            (out_dir / f"followups_{strat}_latest.json").write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )
        summ = payload["summary"]
        print(
            f"[followups:{strat}] EX={summ['execution_accuracy'] * 100:.2f}% "
            f"({summ['ex_correct']}/{summ['total']}) valid={summ['valid_sql_rate'] * 100:.2f}% "
            f"dur={summ['total_duration_sec']}s"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
