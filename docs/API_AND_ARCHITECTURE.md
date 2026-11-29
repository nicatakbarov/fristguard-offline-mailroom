# FristGuard — API Reference, Concurrency & Security Architecture

## 1. Security & Privacy Model (`0 Bytes to Cloud`)

- **Air-Gapped Runtime:** `start.sh` sets `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`. All HuggingFace models (`NLLB-200`, `MiniLM-L12`) load with `local_files_only=True`. All frontend CSS (`tailwind.js`) and web fonts (`fonts.css` + `.woff2`) are served locally from `b2b-app/static/`. Zero external CDN URLs exist in `b2b-app/index.html`.
- **Password Hashing:** Python stdlib `hashlib.scrypt(n=16384, r=8, p=1, dklen=32)` with random 16-byte per-user salts and constant-time verification via `hmac.compare_digest`.
- **Session Management:** Random 256-bit tokens (`secrets.token_urlsafe(32)`) stored in SQLite `sessions` table and issued via `HttpOnly`, `SameSite=Lax` cookie (`fg_session`, 7-day TTL) or `X-Session-Token` header. Disabling or deleting a user immediately deletes all active session rows.
- **Server-Side RBAC Enforcement:** Every protected endpoint resolves the authenticated user via `Depends(get_current_user)`. Department-scoped users (`role='user'` with `department != 'all'`) cannot spoof `?department=` query parameters; `_effective_dept()` clamps all queries (`documents`, `tasks`, `search`, `.ics`) to the user's own department and returns `403 Forbidden` on cross-department mutations, uploads, or admin endpoints.

---

## 2. Concurrency Architecture

Running heavy local AI inference (`llama.cpp`, `NLLB-200`, `MiniLM-L12`) concurrently inside FastAPI's thread pool requires strict resource isolation:

- **`_SLM_SEM = threading.Semaphore(2)`:** Matches `llama-server -np 2 -c 4096`, bounding Metal GPU concurrency while ensuring per-request `httpx` timeouts (`45s`) measure pure inference rather than queue wait time.
- **`_NLLB_LOCK` & `_EMB_LOCK`:** Serializes CPU PyTorch / Rust fast-tokenizer calls to prevent CPU thread thrashing and tokenizer borrow races.
- **Batched Single-Language On-Demand Translation:** `POST /api/process` translates only `[summary_en, *tasks]` into the single active `target_lang` in one `translate_batch()` call; full letter bodies and additional languages are translated lazily via `POST /api/translate/{doc_id}/{lang}?include_letter=0|1`.
- **Zero-Wait SQLite WAL Writes (`_DB_WRITE_LOCK`):** All OCR, SLM, translation, and embedding computation finishes *before* opening a SQLite write connection. SQLite runs in WAL mode (`PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, `busy_timeout=30000`), keeping write transactions under 2 ms.

---

## 3. REST API Reference

### Public Endpoints
| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Serves single-file air-gapped UI (`b2b-app/index.html`) |
| `GET` | `/health` | Returns `{ ocr, slm_server, offline_translator_cached, vault_bytes }` |

### Authentication Endpoints
| Method | Endpoint | Auth | Payload / Params | Description |
| :--- | :--- | :---: | :--- | :--- |
| `POST` | `/api/auth/login` | Public | Form: `username`, `password` | Verifies `scrypt` hash; if Vonage 2FA is enabled, sends Verify v2 SMS OTP and returns `{ requires_2fa: true, challenge_id }`; otherwise sets `HttpOnly` `fg_session` cookie |
| `POST` | `/api/auth/verify-2fa` | Public | Form: `challenge_id`, `code` | Verifies 6-digit SMS OTP with **Vonage Verify v2**, issues `HttpOnly` session cookie, and logs `login_2fa_verified` in ClickHouse Audit Trail |
| `POST` | `/api/auth/resend-2fa` | Public | Form: `challenge_id` | Re-dispatches a fresh Vonage Verify v2 SMS code for an active 2FA challenge |
| `POST` | `/api/admin/users/{user_id}/2fa` | Admin | Form: `enabled` (`0\|1`), `phone` (E.164) | Enables/disables Vonage SMS 2FA ("Lock It Down with 2FA") on any account |
| `POST` | `/api/briefing/audio` | Dept-Scoped | Form: `scope` (`all\|today`), `lang`, `voice_lang` (`en\|de`) | Synthesizes a **Zero-PII Executive Audio Briefing** via **Gradium Voice AI (EU)** covering letter counts, critical/high urgency, department split, EUR exposure, earliest deadline & ≤48h SLA alerts (with offline fallback) |
| `POST` | `/api/alerts/critical-sms` | Admin / Mailroom | Form: `phone` (optional) | Sends a strictly **Zero-PII** critical deadline count alert via Vonage SMS (zero letter text/IBAN/Tax ID) |
| `POST` | `/api/auth/logout` | Any | — | Deletes session row from SQLite and clears `fg_session` cookie |
| `GET` | `/api/auth/me` | User | — | Returns `{ user }` for active session (`401` if expired/revoked) |

### Mailroom Triage, Documents & Translation
| Method | Endpoint | Auth / Scope | Payload / Params | Description |
| :--- | :--- | :---: | :--- | :--- |
| `POST` | `/api/process` | User | Multipart: `file` (PDF/JPG/PNG/HEIC) or `raw_text`, `target_lang` | Runs OCR → Local SLM → Routing Policy → Single-lang summary/task translation → Embedding → SQLite save |
| `POST` | `/api/translate/{doc_id}/{lang}` | Dept-Scoped | Query: `include_letter=0\|1` | Lazy on-demand translation (`tr`, `en`, `de`, `az`), cached in SQLite |
| `GET` | `/api/documents` | Dept-Scoped | Query: `department` (clamped for dept users) | Lists archived documents with tasks, translations, `created_by`, and latencies |
| `POST` | `/api/documents/{doc_id}/department` | Admin / Mailroom | Form: `department` | 1-click re-route of document and all linked tasks (`403` for dept users) |
| `GET` | `/api/uploads/{fname}` | Dept-Scoped | — | Serves original scan/PDF if user owns department or uploaded the scan |

### Tasks & Calendar Exports
| Method | Endpoint | Auth / Scope | Payload / Params | Description |
| :--- | :--- | :---: | :--- | :--- |
| `GET` | `/api/tasks` | Dept-Scoped | Query: `department` | Lists extracted & manual deadline tasks sorted by due date |
| `POST` | `/api/tasks` | User | Form: `task_text`, `due_date`, `owner`, `doc_id`, `sender`, `reference_id`, `amount_due`, `iban` | Creates manual task (`owner` clamped to user's department for dept users) |
| `POST` | `/api/tasks/{task_id}/toggle` | Dept-Scoped | — | Toggles task status between `open` and `done` |
| `POST` | `/api/tasks/{task_id}/owner` | Dept-Scoped | Form: `owner` | Reassigns task to `finance`, `legal`, `hr`, or `operations` |
| `GET` | `/api/tasks/{task_id}/ics` | Dept-Scoped | — | Downloads single RFC 5545 `.ics` event with 3-day `VALARM` |
| `GET` | `/api/tasks-bundle.ics` | Dept-Scoped | — | Downloads `.ics` calendar bundle of all open tasks visible to the user |

### Hybrid Offline AI Search
| Method | Endpoint | Auth / Scope | Payload / Params | Description |
| :--- | :--- | :---: | :--- | :--- |
| `GET` | `/api/search` | Dept-Scoped | Query: `q`, `lang=tr\|en\|de\|az`, `include_answer=0\|1` | Hybrid vector (`MiniLM-L12`) + fuzzy B2B synonym search + extracted fact cards + target-language `Smart Answer` |

### Admin Management Endpoints (`role='admin'` required, `403` otherwise)
| Method | Endpoint | Payload | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/admin/users` | — | Lists all local team accounts |
| `POST` | `/api/admin/users` | Form: `username`, `full_name`, `password`, `role`, `department` | Creates a new local `scrypt`-hashed user |
| `POST` | `/api/admin/users/{user_id}/toggle` | — | Enables/disables user (prevents self-disable; immediately revokes sessions) |
| `DELETE` | `/api/admin/users/{user_id}` | — | Deletes user and revokes sessions (prevents self-delete) |
| `GET` | `/api/admin/analytics` | — | Runs offline **ClickHouse (`chDB`)** OLAP SQL (`sqlite()` + `JSONEachRow` audit log) for P95 latency, EUR exposure, SLA stats & audit trail |
| `POST` | `/api/admin/clear-vault` | — | Clears archived documents, tasks, and uploaded files (preserves team accounts) |
