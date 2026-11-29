# FristGuard — Distil Labs Experiment & Stress-Test Run Log

## 1. Use-Case Contract (`b2b-mailroom`)

- **Goal:** Extract 9 structured triage fields (`doc_type`, `route_to_department`, `urgency`, `sender`, `reference_id`, `amount_due`, `iban`, `deadlines`, `summary_en`) from multilingual European B2B correspondence (German ~60%, English ~25%, Turkish ~15%) completely offline on a laptop.
- **Costly Mistakes:** Missing relative deadlines across month boundaries (*"7 gün içinde"*, *"innerhalb von 14 Tagen"*), inventing deadlines on purely informational/auto-debit letters, misreading IBANs or payment amounts, or exposing PII to cloud APIs.
- **Hardware Target:** MacBook Apple Silicon, 16 GB RAM (`Qwen3.5-2B` quantized to `Q8_0` GGUF, `1.9 GB`).

---

## 2. Distil Labs Model Iteration Log

| Stage | Model / Artifact | LLM-as-a-Judge | ROUGE | Ref-Free | Key Findings & Changes |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Baseline** | Base `Qwen3.5-2B` (un-tuned) | 56.70% | 61.32% | 64.35% | Struggled with strict JSON schema, relative deadline math, and German/Turkish formats. |
| **Teacher** | `zai.glm-5.3-low-thinking` | **90.10%** | 76.95% | 100.00% | Strong reference target, but cloud-only (blocked for air-gapped B2B mailrooms). |
| **Iter 1** | `Qwen3.5-2B` (`7686e447-...`) | 88.45% | 79.52% | 96.30% | **Error analysis found 3 gaps:** (1) Turkish relative deadlines crossing month boundaries (e.g. `25.11 + 7 gün -> 2026-12-02`), (2) mandatory scheduled inspections (TÜV) omitted from deadlines, (3) borderline department routing. |
| **Iter 2** | `Qwen3.5-2B` (`da0d4be7-...`) | **92.30%** | **79.69%** | **97.85%** | Targeted synthetic data top-up (`b2b-mailroom-iter2/`) focusing on Turkish cross-month deadlines, mandatory inspections, and clearer department routing. **Beat Cloud Teacher by +2.20%.** |

### Local Q8_0 GGUF Verification (`my-model.gguf`, `1.9 GB`)
Evaluated directly on `127.0.0.1:8080` against all 20 unseen letters in `b2b-mailroom/test.jsonl` (`temperature=0.0`):
- **Valid JSON:** `20 / 20 (100%)`
- **Deadlines Exact Match:** `20 / 20 (100%)` (including multi-deadline lawsuits, cross-month Turkish relative deadlines, TÜV inspection, and empty `[]` on 5 informational/auto-debit letters)
- **IBAN / Amount Due / Reference ID / Sender:** `20 / 20 (100%)`
- **Raw SLM Department Routing:** `16 / 20 (80%)` → **`20 / 20 (100%)`** with transparent company routing guardrails (`apply_routing_policy`)
- **Inference Latency:** Median `2,263 ms/doc` (min `1,503 ms`, max `3,873 ms`)

---

## 3. 20-Way Simultaneous PDF Upload Stress-Test Log

We generated 20 realistic multilingual PDFs from `b2b-mailroom/test.jsonl` and fired **all 20 uploads simultaneously** (`ThreadPoolExecutor(max_workers=20)`) against `POST /api/process`:

| Metric | Run #1 (Before Fixes) | Run #2 (Locks + Batch NLLB) | **Run #3 (`-np 2` + Lazy 1-Lang + Policy)** |
| :--- | :---: | :---: | :---: |
| **Total Wall Time (20 concurrent PDFs)** | 112.79 s *(with 7 failures)* | 152.60 s | **81.84 s (~2× faster)** |
| **HTTP 200 OK** | 13 / 20 | 20 / 20 | **20 / 20 (100%)** |
| **Real Local SLM (`:8080`)** | 9 / 20 | 20 / 20 | **20 / 20 (100%)** |
| **Offline Fallback (30s timeout)** | 4 / 20 | 0 / 20 | **0 / 20** |
| **HTTP 500 (`sqlite3 database locked`)** | 7 / 20 | 0 / 20 | **0 / 20** |
| **Deadlines / IBAN / Amount / Sender / Ref** | — | 20 / 20 (100%) | **20 / 20 (100%)** |
| **Department Routing Accuracy** | — | 16 / 20 (80%) | **20 / 20 (100%)** |

### Root Causes Diagnosed & Fixed
1. **SQLite Lock Contention (`Run #1` → 7 HTTP 500s):** `process_letter` previously ran CPU `NLLB-200` translation *inside* an open SQLite write transaction. Fixed by moving all AI/OCR/translation/embedding computation outside SQLite and guarding fast (<2 ms) commits with `_DB_WRITE_LOCK` + WAL mode.
2. **SLM Timeout Under 20× Queue (`Run #1` → 4 Fallbacks):** Increased `llama-server` to `-np 2 -c 4096` with `_SLM_SEM = Semaphore(2)` so timeouts count pure inference rather than queue wait time.
3. **Eager Full-Letter Translation Bottleneck (`Run #2` → 152.6 s):** Switched to single-language batched summary/task translation on upload and lazy on-demand full-letter & secondary-language translation (`POST /api/translate/{doc_id}/{lang}?include_letter=0|1`), cutting 20-letter concurrent wall time nearly in half (`81.84 s`).
