# FristGuard — Air-Gapped Private B2B Mailroom AI

> **Built at Big Berlin Hack (`{Tech: Europe}` — Nov 28–29, 2026) · Distil Labs Track + 4/4 Technology Partners**
>
> A **100% offline-first, Zero-PII** B2B mailroom triage, deadline tracking, multilingual translation, OLAP audit analytics, 2FA-secured, voice-briefed workstation powered by a **custom fine-tuned 2B small language model** that **beats its cloud teacher (`92.30%` vs `90.10%`)** on a MacBook.

---

## Hackathon Partner Technologies Integrated (**4/4 Resources + Distil Labs Track**)

| Partner | Category / Side Challenge | Live Integration in FristGuard |
| :--- | :--- | :--- |
| **Distil Labs** | **Main Track Partner** | Fine-tuned `Qwen3.5-2B` Iter 2 (**92.30% > 90.10%** Cloud Teacher), quantized to `1.9 GB` Q8_0 GGUF served locally on `:8080` (`-np 2`) |
| **Aikido Security** | **Tech Partner #1 · Most Secure Build (€1,000)** | Continuous SAST + SCA + AI Security Review — **AES-256-GCM encryption at rest** (vault PII & scans), zero hard-coded credentials, SHA-256 verified model weights, sliding-window rate limiting & brute-force lockout, CSRF/CSP headers, XSS-free event delegation |
| **ClickHouse (`chDB`)** | **Tech Partner #2 · Best Build on ClickHouse** | 100% offline embedded **ClickHouse `26.11.1.1` (`chDB 4.5.1`)** OLAP SQL telemetry (`quantile(0.95)` latency, EUR exposure, SLA breakdown) & immutable `JSONEachRow` RBAC Audit Trail |
| **Vonage** | **Tech Partner #3 · Lock It Down with 2FA** | **Vonage Verify v2** 6-digit SMS OTP 2FA on login (`/api/auth/verify-2fa`) + **Zero-PII Critical Deadline SMS Escalation** (`/api/alerts/critical-sms`) |
| **Gradium** | **Tech Partner #4 · Best Use of Voice** | **Gradium Voice AI (EU endpoint `eu.api.gradium.ai`)** Zero-PII **Executive Audio Briefing** (`POST /api/briefing/audio`) summarizing uploaded letters, critical count, department split, EUR exposure & earliest deadlines |

---

## Why FristGuard?

European SMBs (such as our demo tenant **Nordstern GmbH · HRB 204819**) still receive mission-critical official correspondence via physical mail and PDF scans: *Finanzamt* tax assessments, *Mahnung* payment demands, *Ausländerbehörde* HR permits, *Zollamt* customs clearances, *Kanzlei* court deadlines, and *TÜV* inspections — often across **German, English, and Turkish**.

Missing a single deadline triggers bank account freezes (*Kontopfändung*), customs storage penalties, or legal defaults. Yet uploading confidential tax numbers (*Steuernummer*), IBANs, employee permits, and legal notices to cloud LLM APIs violates strict GDPR / data-residency policies.

**FristGuard keeps 100% of letter PII on-device:**
- **Zero-PII Core Pipeline:** Works in full Airplane Mode (`HF_HUB_OFFLINE=1`, local GGUF model, local OCR, local NLLB-200, local MiniLM embeddings, local ClickHouse `chDB`, local Tailwind & fonts, local SQLite WAL). Even optional cloud voice/SMS features (Gradium & Vonage) transmit **zero bytes of letter content, IBANs, or Tax IDs** — only aggregate counts.
- **Fine-Tuned Small Model Beats Cloud Teacher:** Distilled via **Distil Labs** from `zai.glm-5.3-low-thinking` (`90.10%`) into `Qwen3.5-2B` (`1.9 GB` Q8_0 GGUF), achieving **`92.30%`** LLM-as-a-Judge score (`+35.6%` over base `56.70%`).
- **Enterprise Auth, 2FA & RBAC:** Local `scrypt` authentication with `HttpOnly` cookies, optional **Vonage Verify v2 SMS 2FA**, strict server-side department isolation (`admin`, `mailroom`, `finance`, `legal`, `hr`), and **ClickHouse Audit Trail**.
- **Battle-Tested Under 20× Concurrent Load:** 20 simultaneous multilingual PDF uploads achieved **20/20 HTTP 200**, **20/20 local SLM** (`0` fallbacks), and **100% extraction accuracy** on Deadlines, IBANs, Amounts, Senders, Reference IDs, and Department Routing.

---

## System Architecture

```mermaid
flowchart LR
    U["Browser UI (Offline Tailwind + Local Fonts)"] -->|"scrypt Auth + RBAC"| API["FastAPI Backend (:8000)\nAikido Audited (0 Open Issues)"]
    API <-->|"Verify v2 SMS 2FA\n+ Zero-PII Alerts"| VON["Vonage API"]
    API -->|"PDF / JPG / PNG / HEIC"| OCR["PyMuPDF + Tesseract OCR (DE/EN/TR)"]
    OCR --> SLM["Distil Labs Fine-Tuned SLM\nQwen3.5-2B Q8_0 (:8080, Metal -np 2)"]
    SLM --> POL["Company Routing Guardrails\n(Finance / Legal / HR / Ops)"]
    POL --> TR["On-Demand Single-Lang NLLB-200"]
    POL --> EMB["Local MiniLM-L12 Embeddings"]
    TR --> DB[("SQLite WAL Vault\nDocs · Tasks · Users · Sessions")]
    EMB --> DB
    DB --> CH["ClickHouse Embedded (chDB 4.5.1)\nOffline OLAP SQL + RBAC Audit Log"]
    CH -->|"Zero-PII Aggregate Stats"| GR["Gradium Voice AI (EU)\nExecutive Audio Briefing"]
    DB --> SRCH["Hybrid Offline AI Search\nVector + Fuzzy B2B + Local RAG"]
    DB --> ICS["RFC 5545 .ics Calendar Export"]
```

---

## Model Distillation & Benchmark Results

### 1. Distil Labs Platform Evaluation (`b2b-mailroom` — 20 Unseen Multilingual Letters)

| Model | Runtime | Air-Gapped | LLM-as-a-Judge | ROUGE | Ref-Free | Status |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **FristGuard `Qwen3.5-2B` · Iter 2 (Q8_0 GGUF)** | **Local Metal (1.9 GB)** | **Yes ($0)** | **92.30%** | **79.69%** | **97.85%** | **Active · Beats Teacher** |
| Cloud Teacher (`zai.glm-5.3-low-thinking`) | Cloud API | No (Blocked) | 90.10% | 76.95% | 100.00% | Reference Teacher |
| FristGuard `Qwen3.5-2B` · Iter 1 | Local Metal (1.9 GB) | Yes ($0) | 88.45% | 79.52% | 96.30% | Previous Iteration |
| Base `Qwen3.5-2B` (Un-tuned) | Local Metal | Yes | 56.70% | 61.32% | 64.35% | Baseline |

### 2. Local Q8_0 GGUF Direct Verification (`127.0.0.1:8080`) & 20-Way Concurrent Stress Test

| Evaluation Metric | Local GGUF Direct (20 Unseen Rows) | Full Pipeline: 20 Simultaneous PDF Uploads (Run #3) |
| :--- | :---: | :---: |
| **HTTP / JSON Validity** | 20 / 20 (100% valid JSON) | **20 / 20 HTTP 200** · **0 Fallbacks** · **0 Errors** |
| **Deadlines (incl. relative & multi-date)** | **20 / 20 (100%)** | **20 / 20 (100%)** |
| **IBAN / Amount Due / Reference / Sender** | **20 / 20 (100%)** | **20 / 20 (100%)** |
| **Department Routing** | 16 / 20 raw SLM (80%) | **20 / 20 (100%)** with company routing policy |
| **Latency / Throughput** | Median **2,263 ms/doc** (min 1,503 ms) | **81.84 s** total for 20 concurrent PDFs (down from 152.6 s) |

> Full iteration history, error analysis (`Iter 1 → Iter 2`), and concurrency engineering logs (`Run #1 → #2 → #3`) are documented in [`docs/RUN_LOG.md`](docs/RUN_LOG.md).

---

## Core Features

1. **Batch Scan & Triage (`Scan & Triage`):**
   - Multi-file drag-and-drop upload (`PDF`, `PNG`, `JPG`, `HEIC`) or raw text paste with live percentage progress bar.
   - Horizontally scrollable results carousel so every letter in a batch can be reviewed sequentially; left intake panel auto-resets after processing.
   - Extracts 9 structured B2B fields (`doc_type`, `route_to_department`, `urgency`, `sender`, `reference_id`, `amount_due`, `iban`, `deadlines`, `summary_en`), converting relative deadlines (*"7 gün içinde"*, *"innerhalb von 14 Tagen"*) into exact `YYYY-MM-DD` ISO dates.
2. **Fast Single-Language + On-Demand Translation (`TR | EN | DE | AZ`):**
   - On upload, translates only the 1-sentence summary & action tasks into the single active UI language.
   - Full letter body and alternative languages translate lazily on-demand only when clicked and are cached in SQLite.
3. **Encrypted Local Document Vault & 1-Click Re-route (`Document Vault`):**
   - Live department counters (`All · FINANCE · LEGAL · HR · OPERATIONS`), scan preview modal, uploader audit trail (`@username`), and 1-click **Re-route Department** for `admin` & `mailroom` (atomically syncs linked tasks).
4. **Tasks & SLA Queue (`Tasks`):**
   - Urgency/SLA badges (`Overdue`, `≤ 48h`, `Xd left`, `Done`), direct source-letter preview links, quick-add tasks, and single or bulk **RFC 5545 `.ics` Calendar Export** with 3-day advance `VALARM` reminders.
5. **Hybrid Offline AI Search (`Offline AI Search`):**
   - Combines multilingual vector similarity (`MiniLM-L12`), diacritic-folded fuzzy token matching (`steur id` → `Steuernummer`), B2B multilingual synonym expansion (`DE/EN/TR/AZ`), pinned copyable fact cards (`Steuernummer`, `IBAN`, `Amount`, `Deadline`), and a guaranteed target-language `Smart Answer` (`TR | EN | DE | AZ`).
6. **100% Local Auth, RBAC, Vonage 2FA & ClickHouse OLAP Console (`Admin Telemetry`):**
   - Local `scrypt` password hashing + `HttpOnly` session cookies (`fg_session`), optional **Vonage Verify v2 SMS 2FA** (`Lock 2FA` per account) + **Zero-PII Critical SMS Alert**, strict server-side department isolation, and team account management.
   - Live offline **ClickHouse (`chDB 4.5.1`) OLAP Analytics & GDPR Audit Trail**: tracks EUR financial exposure, P95 SLM latency per department, SLA workload bars, and an immutable `JSONEachRow` audit log (`login`, `letter_triaged`, `doc_rerouted`, `vault_search`, `gradium_audio_briefing`).
7. **Zero-PII Executive Audio Briefing (`Audio Brief` — Gradium Voice AI):**
   - 1-click spoken executive summary (powered by **Gradium EU Neural TTS** with offline browser speech fallback) reporting total letters, critical/high urgency counts, department routing split, total EUR financial exposure, earliest open deadline, and `≤ 48h` urgent SLA alerts — strictly RBAC-scoped with **0 bytes of private letter text** sent externally.

---

## APIs, Frameworks & Tools Used

| Layer | Technology / Tool | Role in FristGuard |
| :--- | :--- | :--- |
| **SLM Training & Eval** | **Distil Labs** (`distil-cli`, Teacher `zai.glm-5.3-low-thinking`, Student `Qwen3.5-2B`) | Synthetic data generation, LLM-as-a-Judge evaluation, LoRA fine-tuning (Iter 1 → Iter 2) |
| **Local LLM Inference** | **llama.cpp** (`llama-server`, `convert_hf_to_gguf.py`, `llama-quantize`) | Serving merged `Qwen3.5-2B` Q8_0 GGUF on Apple Silicon Metal (`-np 2 -c 4096`) |
| **Backend Framework** | **FastAPI** + **Uvicorn** + **httpx** | Async/threaded REST API, cookie auth, RBAC enforcement, semaphore-bounded concurrency |
| **OCR & Document Parsing** | **PyMuPDF (`fitz`)**, **Tesseract OCR** (`deu+eng+tur`), **Pillow**, **pillow-heif** | Native PDF text extraction + scanned PDF/image/iPhone HEIC OCR |
| **Offline Translation** | **Meta `facebook/nllb-200-distilled-600M`** (`transformers`, `torch`) | On-demand batched offline translation across DE, EN, TR, AZ |
| **Offline Embeddings** | **`paraphrase-multilingual-MiniLM-L12-v2`** (`transformers`, `torch`) | Multilingual semantic vector search across archived correspondence |
| **Database & Storage** | **SQLite 3** (WAL mode, indexed tables) + stdlib `hashlib.scrypt` / `secrets` | Persistent local vault, tasks, hashed users, session tokens |
| **Voice Executive Brief** | **Gradium Voice AI** (`gradium==0.6.5`, EU endpoint `eu.api.gradium.ai`) | Zero-PII spoken Daily Executive Audio Briefing (letter count, critical/high, dept split, EUR exposure, earliest deadline & 48h SLA alerts) with offline fallback |
| **2FA & Zero-PII Alerts** | **Vonage** (`Verify v2` SMS OTP + SMS API via `httpx`) | "Lock It Down with 2FA" SMS authentication for sensitive accounts + Zero-PII Critical deadline SMS alerts |
| **OLAP Analytics & Audit** | **ClickHouse (`chDB 4.5.1` · ClickHouse `26.11.1.1`)** | 100% offline embedded columnar SQL analytics (P95 latency, EUR exposure, SLA breakdown) & RBAC audit log |
| **Security Auditing** | **Aikido Security** (SAST + SCA dependency scanner — **0 vulnerabilities**) | Continuous vulnerability scanning, pinned dependency hardening, path-traversal prevention |
| **Frontend & Design** | **Google Stitch** (Material Design 3 system), **Tailwind CSS** (bundled locally), **Material Symbols** (bundled locally) | Zero-CDN responsive Light/Dark UI (`b2b-app/index.html` + `b2b-app/static/`) |

> Complete REST API endpoint specifications and security details are documented in [`docs/API_AND_ARCHITECTURE.md`](docs/API_AND_ARCHITECTURE.md).

---

## Setup & Installation

### Prerequisites
- macOS (Apple Silicon recommended, 16 GB RAM) or Linux with Python **3.12+**
- [Homebrew](https://brew.sh/) (macOS) for `llama.cpp` and `tesseract`

### 1. Clone the Repository
```bash
git clone https://github.com/nicatakbarov/fristguard-offline-mailroom.git
cd fristguard-offline-mailroom
```

### 2. Install System Dependencies (`llama.cpp` & `tesseract`)
```bash
brew install llama.cpp tesseract tesseract-lang
```

### 3. Create Python Virtual Environment & Install Packages
```bash
python3 -m venv .venv312
.venv312/bin/pip install --upgrade pip
.venv312/bin/pip install -r b2b-app/requirements.txt
```

### 4. Cache Offline Translation & Embedding Models (One-Time Setup)
```bash
.venv312/bin/python b2b-app/download_models.py
```

### 5. Download the Fine-Tuned `my-model.gguf` (1-Command Pre-Built Release)
Download our merged & quantized **FristGuard `Qwen3.5-2B` Iter 2 (`92.30%`, Q8_0 GGUF, 1.9 GB)** directly from [GitHub Releases (`v1.0.0`)](https://github.com/nicatakbarov/fristguard-offline-mailroom/releases/tag/v1.0.0):
```bash
curl -fL -o my-model.gguf \
  https://github.com/nicatakbarov/fristguard-offline-mailroom/releases/download/v1.0.0/my-model.gguf
```
*(Or simply run `./start.sh --download-model` in Step 7! If `my-model.gguf` is omitted, FristGuard starts immediately in deterministic `Offline Fallback` mode so all UI, RBAC, ClickHouse OLAP, and search features remain testable.)*

### 6. Optional: Configure Partner API Keys (`.env`)
Copy `.env.example` to `.env` (gitignored) to enable live **Vonage SMS 2FA / Alerts** and **Gradium EU Neural Voice**:
```bash
cp .env.example .env
# Fill in VONAGE_API_KEY, VONAGE_API_SECRET, and GRADIUM_API_KEY
```
*(Core mailroom triage, ClickHouse `chDB` analytics, NLLB translation, MiniLM search, and local browser voice fallback work 100% offline without any API keys.)*

### 7. Launch Completely Offline
```bash
chmod +x start.sh
./start.sh
```
Open **http://127.0.0.1:8000** in your browser. (`start.sh` sets `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`, starts `llama-server` on `:8080` with 2 parallel slots, and launches FastAPI on `:8000`.)

### 8. Try Immediately with 10 Realistic DIN 5008 Demo Letters (DE & EN)
We included **10 realistic DIN 5008 German & English B2B letters** (**5 scanned `.png` images** with official letterheads, stamps & fold lines for live Tesseract OCR + **5 official `.pdf` letters**) across Finance, Legal, HR & Operations directly in [`demo-letters/`](demo-letters/) — drag and drop 1 or all 10 files at once into **Scan & Triage**!
*(Optional: generate all 20 stress-test PDFs locally with `.venv312/bin/python b2b-app/generate_test_pdfs.py`.)*

---

## Default Local Role Accounts (Auto-Bootstrapped Securely on First Run)

To enforce **zero hard-coded credentials** in source control, FristGuard automatically generates unique random `scrypt`-hashed passwords on first run and writes them to an owner-only file **`b2b-app/.bootstrap_credentials.txt` (`chmod 600`, gitignored)** — or you may pre-set `FG_ADMIN_PASSWORD` / per-role passwords in `.env` before launch.

| Username | Role | Department Scope | Capabilities |
| :--- | :--- | :--- | :--- |
| `admin` | `admin` | `ALL` | Full vault, Admin Telemetry, ClickHouse OLAP, team user CRUD, Vonage 2FA config, Clear Vault |
| `mailroom` | `mailroom` | `ALL` | Scan & triage for all departments, 1-click document Re-route (no Admin console) |
| `finance` | `user` | `FINANCE` | Strictly scoped to Finance documents, tasks, `.ics`, and search (`403` on others) |
| `legal` | `user` | `LEGAL` | Strictly scoped to Legal documents, tasks, `.ics`, and search |
| `hr` | `user` | `HR` | Strictly scoped to HR documents, tasks, `.ics`, and search |

---

## Repository Structure

```text
├── b2b-app/
│   ├── server.py               # FastAPI server: auth, RBAC, OCR, SLM, NLLB, hybrid search, .ics
│   ├── index.html              # Single-file air-gapped UI (Login + 5-tab workstation)
│   ├── static/                 # Locally bundled Tailwind CSS + Instrument Sans / Red Hat / Icons
│   ├── download_models.py      # One-time pre-cache script for NLLB-200 & MiniLM-L12
│   ├── generate_test_pdfs.py   # Reproducible generator for 20 multilingual B2B test PDFs
│   ├── requirements.txt        # Python dependencies
│   └── test_e2e.py             # End-to-end API smoke test
├── b2b-mailroom/               # Iteration 1 Distil Labs dataset (train/test JSONL, config, prompt)
├── b2b-mailroom-iter2/         # Iteration 2 Distil Labs config & targeted generation instructions
├── demo-letters/               # 10 realistic DIN 5008 DE & EN letters (5 scanned PNGs + 5 PDFs)
├── docs/
│   ├── API_AND_ARCHITECTURE.md # Complete REST API reference, concurrency & security model
│   └── RUN_LOG.md              # Distil Labs Iter 1→2 log + 20-way concurrent stress-test log
├── .env.example                # Optional Vonage & Gradium credential template (secrets stay in .env)
├── start.sh                    # One-command air-gapped launcher (:8080 SLM + :8000 Web App)
└── LICENSE                     # MIT License
```

---

## License

Released under the [MIT License](LICENSE).
