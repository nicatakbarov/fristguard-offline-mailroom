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
| **Vonage** | **Tech Partner #3 · Lock It Down with 2FA** | **Vonage Verify SMS OTP** (6-digit SMS 2FA on login via `/api/auth/verify-2fa`) + **Zero-PII Critical Deadline SMS Escalation** (`/api/alerts/critical-sms`) |
| **Gradium** | **Tech Partner #4 · Best Use of Voice** | **Gradium Voice AI (EU endpoint `eu.api.gradium.ai`, female neural voices `Rachel` EN / `Valerie` DE)** Zero-PII **Executive Audio Briefing** (`POST /api/briefing/audio`) summarizing uploaded letters, critical count, department split, EUR exposure & earliest deadlines |

---

## Why FristGuard?

European SMBs (such as our demo tenant **Nordstern GmbH · HRB 204819**) still receive mission-critical official correspondence via physical mail and PDF scans: *Finanzamt* tax assessments, *Mahnung* payment demands, *Ausländerbehörde* HR permits, *Zollamt* customs clearances, *Kanzlei* court deadlines, and *TÜV* inspections — often across **German, English, and Turkish**.

Missing a single deadline triggers bank account freezes (*Kontopfändung*), customs storage penalties, or legal defaults. Yet uploading confidential tax numbers (*Steuernummer*), IBANs, employee permits, and legal notices to cloud LLM APIs violates strict GDPR / data-residency policies.

**FristGuard keeps 100% of letter PII on-device:**
- **Zero-PII Core Pipeline:** Works in full Airplane Mode (`HF_HUB_OFFLINE=1`, local GGUF model, local OCR, local NLLB-200, local MiniLM embeddings, local ClickHouse `chDB`, local Tailwind & fonts, local SQLite WAL). Even optional cloud voice/SMS features (Gradium & Vonage) transmit **zero bytes of letter content, IBANs, or Tax IDs** — only aggregate counts.
- **Fine-Tuned Small Model Beats Cloud Teacher:** Distilled via **Distil Labs** from `zai.glm-5.3-low-thinking` (`90.10%`) into `Qwen3.5-2B` (`1.9 GB` Q8_0 GGUF), achieving **`92.30%`** LLM-as-a-Judge score (`+35.6%` over base `56.70%`).
- **Enterprise Auth, 2FA & RBAC:** Local `scrypt` authentication with `HttpOnly`, `SameSite=Strict` SHA-256-hashed session cookies, optional **Vonage Verify SMS 2FA**, strict server-side department isolation (`admin`, `mailroom`, `finance`, `legal`, `hr`), Admin-only audit-logged deletion, and **ClickHouse Audit Trail**.
- **Battle-Tested Under 20× Concurrent Load:** 20 simultaneous multilingual PDF uploads achieved **20/20 HTTP 200**, **20/20 local SLM** (`0` fallbacks), and **100% extraction accuracy** on Deadlines, IBANs, Amounts, Senders, Reference IDs, and Department Routing.

---

## System Architecture

```mermaid
flowchart LR
    U["Browser UI (Offline Tailwind + Local Fonts)"] -->|"scrypt Auth + RBAC"| API["FastAPI Backend (:8000)\nAikido Audited (0 Open Issues)"]
    API <-->|"Verify SMS 2FA\n+ Zero-PII Alerts"| VON["Vonage API"]
    API -->|"PDF / JPG / PNG / HEIC"| OCR["PyMuPDF + Tesseract OCR (DE/EN/TR)"]
    OCR --> SLM["Distil Labs Fine-Tuned SLM\nQwen3.5-2B Q8_0 (:8080, Metal -np 2)"]
    SLM --> POL["Company Routing Guardrails\n(Finance / Legal / HR / Ops)"]
    POL --> TR["On-Demand Single-Lang NLLB-200"]
    POL --> EMB["Local MiniLM-L12 Embeddings"]
    TR --> DB[("SQLite WAL Vault (AES-256-GCM)\nDocs · Tasks · Users · Sessions")]
    EMB --> DB
    DB --> CH["ClickHouse Embedded (chDB 4.5.1)\nOffline OLAP SQL + RBAC Audit Log"]
    CH -->|"Zero-PII Aggregate Stats"| GR["Gradium Voice AI (EU)\nExecutive Audio Briefing"]
    DB --> SRCH["Hybrid Offline AI Search\nMailroom Thread + Live Scan Evidence"]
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

1. **Batch Scan & Split Verification (`Scan & Triage`):**
   - Multi-file drag-and-drop upload (`PDF`, `PNG`, `JPG`, `HEIC`) with instant 5-column multi-file thumbnail previews, collapsible `Advanced` raw text/language drawer, and a **persistent live batch progress card** (per-file status pills + pending thumbnails visible from `1/N` to `100%`).
   - Side-by-side **Split Verification**: left column displays the **Original scan** with floating `Remove` & `Zoom` Lightbox pills and a 5-column batch filmstrip; right column renders the **Signature Document Brief** with **Conditional Fields** (hiding empty Amount/IBAN/Reference headings), unified `Add Letter` + `Save to Vault` footer, and exact `YYYY-MM-DD` relative deadline conversion.
2. **Fast Single-Language + On-Demand Translation (`TR | EN | DE | AZ`):**
   - On upload, translates only the 1-sentence summary & action tasks into the single active UI language.
   - Full letter body and alternative languages translate lazily on-demand only when clicked and are cached in SQLite.
3. **Encrypted Local Document Vault & Unified `Filter` Panel (`Document Vault`):**
   - AES-256-GCM encrypted storage, unified collapsible **`Filter`** panel (Department with live counts, Urgency `Critical/High/Normal`, Sort by `Newest/Deadline/Amount`, removable active chips), scan preview modal, 1-click **Re-route Department** (`admin` & `mailroom`), and **Admin-only individual Delete** permanently logged to the Audit Trail.
4. **Tasks & SLA Queue (`Tasks`):**
   - Persistent task creation timestamps (`created_at`), **click-anywhere task completion** (fills checkbox + bold `line-through`), unified collapsible **`Filter`** panel (Status, SLA `≤ 48h`, Department, Sort by `Deadline/Newest created`), direct source-letter links, Admin-only audit-logged task deletion, and single or bulk **RFC 5545 `.ics` Calendar Export** (`VALARM` reminders).
5. **Mailroom AI Thread & Live Scan Evidence (`AI Search`):**
   - Multi-turn local RAG conversation combining multilingual vector search (`MiniLM-L12`), diacritic-folded fuzzy token matching (`steur id` → `Steuernummer`), B2B synonym expansion (`DE/EN/TR/AZ`), EUR exposure / earliest deadline summaries, and copyable fact cards (`Steuernummer`, `IBAN`).
   - Clicking any **`[1]` / `[2]`** citation pill immediately loads the real encrypted scan/PDF, 2×2 metadata, highlighted excerpt, and 1-click **`Create Task`** / **`Full Scan`** actions in the sticky **Live Scan Evidence** drawer.
6. **100% Local Auth, RBAC, Vonage 2FA & ClickHouse OLAP Console (`Admin Telemetry`):**
   - Clean enterprise login (`AI Brief Management`), `scrypt` hashing + `HttpOnly` `SameSite=Strict` cookies, optional **Vonage Verify SMS 2FA** (`Lock 2FA` per account) + **Zero-PII Critical SMS Alert**, strict server-side department isolation, and team account management.
   - Live offline **ClickHouse (`chDB 4.5.1`) OLAP Analytics & GDPR Audit Trail**: tracks EUR financial exposure, P95 SLM latency per department, SLA workload bars, and an immutable `JSONEachRow` audit log (`login`, `letter_triaged`, `doc_rerouted`, `vault_search`, `gradium_audio_briefing`, `admin_delete_document`, `admin_delete_task`).
7. **Zero-PII Executive Audio Briefing (`Audio Briefing` — Gradium Voice AI):**
   - 1-click spoken executive summary (powered by **Gradium EU Neural TTS** using female voices **`Rachel` (EN)** & **`Valerie` (DE)** with offline browser speech fallback) reporting total letters, critical/high urgency counts, department routing split, total EUR financial exposure, earliest open deadline, and `≤ 48h` urgent SLA alerts — strictly RBAC-scoped with **0 bytes of private letter text** sent externally.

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
| **2FA & Zero-PII Alerts** | **Vonage** (`Verify API` SMS OTP + SMS API via `httpx`) | "Lock It Down with 2FA" 6-digit SMS authentication (`workflow_id=6`) + Zero-PII Critical deadline SMS alerts |
| **OLAP Analytics & Audit** | **ClickHouse (`chDB 4.5.1` · ClickHouse `26.11.1.1`)** | 100% offline embedded columnar SQL analytics (P95 latency, EUR exposure, SLA breakdown) & RBAC audit log |
| **Security Auditing** | **Aikido Security** (SAST + SCA + AI Security Review — **0 open issues**) | AES-256-GCM at rest, SHA-256 weight verification, rate limiting, CSRF/CSP hardening, XSS-free event delegation |
| **Frontend & Design** | **Google Stitch** (Stitch 6 Design System), **Tailwind CSS** (local), **Space Grotesk / Space Mono / Instrument Sans / Material Symbols** (local) | Zero-CDN responsive Light/Dark UI (`b2b-app/index.html` + `b2b-app/static/`) |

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

### 7. Launch Completely Offline (1 Command)
```bash
chmod +x start.sh
./start.sh --download-model
```
*(Downloads & SHA-256-verifies `my-model.gguf` if not present, enforces `chmod 600` on local keys, sets `HF_HUB_OFFLINE=1`, starts `llama-server` on `127.0.0.1:8080`, and launches FastAPI on `http://127.0.0.1:8000`.)*

### 8. Judge Onboarding — 5-Minute Live Walkthrough
1. **Retrieve your auto-generated first-run credentials** (created securely on first boot with `chmod 600`, zero hard-coded passwords in Git):
   ```bash
   cat b2b-app/.bootstrap_credentials.txt
   ```
   Open **http://127.0.0.1:8000** and sign in as **`admin`**.
2. **Batch Scan & Split Verification (`Scan & Triage`):** Drag and drop 3–5 letters from [`demo-letters/`](demo-letters/) (10 realistic DIN 5008 DE & EN scans/PDFs included!) and click **Analyze** — observe live batch progress pills, side-by-side **Original scan + Zoom Lightbox**, **Conditional Fields**, and instant `TR / EN / DE / AZ` translation.
3. **Vault & Tasks (`Document Vault` / `Tasks`):** Open the unified **`Filter`** panels (Department, Urgency, SLA, Sort), click any task text to check & strike through `Done` (with `created_at` timestamps), export `.ics`, or test Admin-only delete (automatically recorded in the Audit Trail).
4. **Conversational RAG (`AI Search`):** Ask `"steur id"` or `"payment deadlines"` in **Mailroom AI Thread** (`⌘K`), then click any **`[1]`** citation pill to inspect the real scanned letter and highlighted excerpt in **Live Scan Evidence**.
5. **Voice, OLAP & 2FA (`Audio Briefing` & `Admin Telemetry`):** Click **Audio Briefing** in the header (Gradium EU female voice or offline fallback), then open **Admin Telemetry** to inspect **Distil Labs Iter 2 (`92.30%`) benchmarks**, **ClickHouse `chDB` OLAP SQL + Audit Trail**, and **Vonage SMS 2FA**.

*(Optional automated verification: run `.venv312/bin/python b2b-app/test_e2e.py` for an isolated end-to-end smoke test covering Auth, OCR/SLM, Tasks, AI Search, ClickHouse OLAP, and Admin Audit Deletion.)*

---

## Local RBAC Accounts (Auto-Bootstrapped Securely on First Run)

To enforce **zero hard-coded credentials** in source control, FristGuard automatically generates unique random `scrypt`-hashed passwords on first run and writes them to an owner-only file **`b2b-app/.bootstrap_credentials.txt` (`chmod 600`, gitignored)** — or you may pre-set `FG_ADMIN_PASSWORD` / per-role passwords in `.env` before launch.

| Username | Role | Department Scope | Capabilities |
| :--- | :--- | :--- | :--- |
| `admin` | `admin` | `ALL` | Full vault, Admin Telemetry, ClickHouse OLAP, team user CRUD, Vonage 2FA config, Audit-logged Delete, Clear Vault |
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
│   ├── static/                 # Locally bundled Tailwind CSS + Space Grotesk / Space Mono / Instrument Sans / Icons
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
