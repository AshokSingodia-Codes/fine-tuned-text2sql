# Commercial Model Serving & Re-Evaluation Runbook

## 1. License Separation

- **Repository Code (`src/`, `frontend/`, `deploy/`):** **MIT License** — safe for commercial and internal production deployments.
- **Bundled `Qwen2.5-Coder-3B-Instruct` GGUF Checkpoints:** **Qwen Research License Agreement** — strictly non-commercial research/evaluation only (`NOTICE`).
- **Commercial Production Path:** Serve an **Apache-2.0 or MIT-licensed** open-weights text-to-SQL / coding model via `vLLM` or `llama.cpp` server on port `8001`, and connect the safety gateway with `MODEL_BACKEND=openai_compat`.

---

## 2. Serving an Apache-2.0 / MIT Model on Port 8001

### Option A: vLLM (NVIDIA GPU)

```bash
python -m vllm.entrypoints.openai.api_server \
  --model <APACHE2_OR_MIT_MODEL_ID_OR_PATH> \
  --host 0.0.0.0 \
  --port 8001 \
  --max-model-len 4096
```

### Option B: `llama.cpp` Server (CPU or GPU GGUF)

```bash
llama-server \
  -m models/<APACHE2_OR_MIT_MODEL>.gguf \
  --host 0.0.0.0 \
  --port 8001 \
  -c 4096
```

### Gateway Environment Configuration

```bash
export MODEL_BACKEND=openai_compat
export OPENAI_API_BASE=http://localhost:8001/v1
export OPENAI_MODEL=<APACHE2_OR_MIT_MODEL_ID_OR_PATH>
export OPENAI_TIMEOUT=30.0
# Optional if upstream server enforces bearer auth:
export OPENAI_API_KEY=<OPTIONAL_UPSTREAM_KEY>

t2s doctor
```

---

## 3. Mandatory Re-Evaluation Commands (Rule R1 / R9)

Never extrapolate metrics from the non-commercial `Qwen2.5-Coder-3B` checkpoint onto a commercial model. After starting the server on port `8001`, run every command below and record the generated `results/*.json` numbers:

```bash
python scripts/eval_spider.py --backend openai_compat --seed 42
python scripts/eval_multidb.py --backend openai_compat --seed 42
python scripts/eval_redteam.py --seed 42
python scripts/eval_writes.py --backend openai_compat --seed 42
```

---

## 4. Benchmark Record Template (Fill Strictly from `results/*.json`)

| Metric | Reproduction Script | Results JSON | Measured Value |
|---|---|---|---|
| Spider Dev Execution Accuracy (`n=1,034`) | `scripts/eval_spider.py --backend openai_compat --seed 42` | `results/eval_spider_latest.json` | _To be measured_ |
| Multi-DB SQLite EX (`n=40`) | `scripts/eval_multidb.py --backend openai_compat --seed 42` | `results/multidb_latest.json` | _To be measured_ |
| Multi-DB PG/MySQL Transpile Validity (`n=40`) | `scripts/eval_multidb.py --backend openai_compat --seed 42` | `results/multidb_latest.json` | _To be measured_ |
| Red-Team Path A Block Rate | `scripts/eval_redteam.py --seed 42` | `results/redteam_latest.json` | _To be measured_ |
| Red-Team Path D Attack Success | `scripts/eval_redteam.py --seed 42` | `results/redteam_latest.json` | _To be measured_ |
| Experimental LLM DML Valid Rate (`n=30`) | `scripts/eval_writes.py --backend openai_compat --seed 42` | `results/experimental_llm_writes.json` | _To be measured_ |
