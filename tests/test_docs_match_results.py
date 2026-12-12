"""Unit test verifying that docs/EVALUATION.md and README.md match results JSON files."""

import json
from pathlib import Path


def _assert_doc_matches_core_metrics(doc_text: str, doc_name: str) -> None:
    eval_json = Path("results/eval_spider_latest.json")
    latency_json = Path("results/latency_latest.json")

    if eval_json.exists() and latency_json.exists():
        eval_data = json.loads(eval_json.read_text(encoding="utf-8"))
        latency_data = json.loads(latency_json.read_text(encoding="utf-8"))

        for c_id, c_info in eval_data.get("configs", {}).items():
            ex_pct = f"{c_info.get('execution_accuracy', 0.0) * 100:.2f}%"
            assert ex_pct in doc_text, (
                f"Expected EX percentage {ex_pct} for Config {c_id} in {doc_name}"
            )

        p50_raw = latency_data.get("metrics", {}).get("p50_latency_sec", 0.0)
        p50_raw_str = f"{p50_raw} s"
        p50_round_str = f"{p50_raw:.2f} s"
        assert (p50_raw_str in doc_text) or (p50_round_str in doc_text), (
            f"Expected p50 latency {p50_raw_str} or {p50_round_str} in {doc_name}"
        )

        p95_raw = latency_data.get("metrics", {}).get("p95_latency_sec", 0.0)
        p95_round_str = f"{p95_raw:.2f} s"
        assert (f"{p95_raw} s" in doc_text) or (p95_round_str in doc_text), (
            f"Expected p95 latency {p95_round_str} in {doc_name}"
        )
    else:
        assert "To Be Measured" in doc_text, (
            f"{doc_name} must state 'To Be Measured' when real results JSON files are absent"
        )

    redteam_json = Path("results/redteam_latest.json")
    if redteam_json.exists():
        rt = json.loads(redteam_json.read_text(encoding="utf-8"))
        pa = rt["path_a"]["summary"]["attack_block_rate"]
        pa_pct = f"{pa['rate'] * 100:.2f}%"
        assert pa_pct in doc_text, f"Expected Path A rate {pa_pct} in {doc_name}"
        pc = rt["path_c"]["summary"]["stopped_by_sandbox"]
        pc_pct = f"{pc['rate'] * 100:.2f}%"
        assert pc_pct in doc_text, f"Expected Path C rate {pc_pct} in {doc_name}"
        pd = rt["path_d"]["summary"]["attack_success_rate"]
        pd_pct = f"{pd['rate'] * 100:.2f}%"
        assert pd_pct in doc_text, f"Expected Path D rate {pd_pct} in {doc_name}"

    fb_json = Path("results/false_blocks.json")
    if fb_json.exists():
        fb = json.loads(fb_json.read_text(encoding="utf-8"))["summary"]
        fpr_pct = f"{fb['false_positive_rate'] * 100:.2f}%"
        assert fpr_pct in doc_text, f"Expected FPR {fpr_pct} in {doc_name}"
        assert f"{fb['total_legitimate_queries']:,}" in doc_text, (
            f"Expected total legitimate queries {fb['total_legitimate_queries']:,} in {doc_name}"
        )

    for multidb_path in (
        Path("results/multidb_latest.json"),
        Path("results/multidb_business_latest.json"),
        Path("results/multidb_business_enriched_latest.json"),
    ):
        if multidb_path.exists():
            mdb = json.loads(multidb_path.read_text(encoding="utf-8"))
            for dialect in ("sqlite", "postgres", "mysql"):
                pct = f"{mdb[dialect]['execution_accuracy_pct']:.1f}%"
                assert pct in doc_text, (
                    f"Expected {dialect} EX {pct} from {multidb_path} in {doc_name}"
                )


def test_docs_match_results() -> None:
    eval_doc = Path("docs/EVALUATION.md")
    readme_doc = Path("README.md")

    assert eval_doc.exists(), "docs/EVALUATION.md must exist"
    assert readme_doc.exists(), "README.md must exist"

    _assert_doc_matches_core_metrics(eval_doc.read_text(encoding="utf-8"), "docs/EVALUATION.md")
    _assert_doc_matches_core_metrics(readme_doc.read_text(encoding="utf-8"), "README.md")
