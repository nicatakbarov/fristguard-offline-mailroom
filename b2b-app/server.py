import base64, hashlib, hmac, io, json, os, re, secrets, sqlite3, threading, time, uuid
from difflib import SequenceMatcher
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
import fitz, httpx, pillow_heif, pytesseract, torch
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
try:
    import chdb
    _CHDB_VER = getattr(chdb, "__version__", "unknown")
    _CH_ENGINE_VER = chdb.query("SELECT version()", "TabSeparated").bytes().decode("utf-8", errors="ignore").strip()
except Exception:
    chdb = None
    _CHDB_VER = ""
    _CH_ENGINE_VER = ""
try:
    import gradium
    _GRADIUM_AVAILABLE = True
except Exception:
    gradium = None
    _GRADIUM_AVAILABLE = False
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from transformers import AutoModel, AutoModelForSeq2SeqLM, AutoTokenizer

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = 25_000_000  # Anti decompression-bomb guard
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "mailroom.db"
VAULT_KEY_PATH = BASE_DIR / ".vault.key"
BOOTSTRAP_CREDS_PATH = BASE_DIR / ".bootstrap_credentials.txt"
AUDIT_LOG_PATH = BASE_DIR / "audit_events.jsonl"
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
try:
    os.chmod(UPLOAD_DIR, 0o700)
except OSError:
    pass
_CH_DB_SQL = str(DB_PATH).replace("'", "''")
_CH_AUDIT_SQL = str(AUDIT_LOG_PATH).replace("'", "''")

def _load_dotenv_file() -> None:
    """Zero-dependency .env loader (keeps secrets out of Git while adding 0 SCA packages)."""
    for env_path in (BASE_DIR.parent / ".env", BASE_DIR / ".env"):
        if not env_path.is_file():
            continue
        for raw_ln in env_path.read_text(encoding="utf-8").splitlines():
            ln = raw_ln.strip()
            if not ln or ln.startswith("#") or "=" not in ln:
                continue
            k, v = ln.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and v:
                os.environ.setdefault(k, v)

_load_dotenv_file()

def _chmod_owner_only(path: Path, mode: int = 0o600) -> None:
    try:
        if path.exists():
            os.chmod(path, mode)
    except OSError:
        pass

def _load_or_create_vault_key() -> bytes:
    """Load 256-bit AES-GCM master key from FG_VAULT_KEY or owner-only local keyfile (0600)."""
    env_b64 = os.environ.get("FG_VAULT_KEY", "").strip()
    if env_b64:
        raw = base64.b64decode(env_b64)
        if len(raw) == 32:
            return raw
    if VAULT_KEY_PATH.is_file():
        _chmod_owner_only(VAULT_KEY_PATH, 0o600)
        raw = base64.b64decode(VAULT_KEY_PATH.read_text(encoding="ascii").strip())
        if len(raw) == 32:
            return raw
    key = secrets.token_bytes(32)
    fd = os.open(str(VAULT_KEY_PATH), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    try:
        os.write(fd, base64.b64encode(key) + b"\n")
    finally:
        os.close(fd)
    return key

_VAULT_AEAD = AESGCM(_load_or_create_vault_key())
_ENC_PREFIX = "enc:v1:"
_FILE_ENC_MAGIC = b"FGENC1"

def _enc_str(val: Optional[str]) -> Optional[str]:
    if val is None or val == "":
        return val
    s = str(val)
    if s.startswith(_ENC_PREFIX):
        return s
    nonce = secrets.token_bytes(12)
    ct = _VAULT_AEAD.encrypt(nonce, s.encode("utf-8"), None)
    return _ENC_PREFIX + base64.b64encode(nonce + ct).decode("ascii")

def _dec_str(val: Optional[str]) -> Optional[str]:
    if val is None or val == "":
        return val
    s = str(val)
    if not s.startswith(_ENC_PREFIX):
        return s
    try:
        blob = base64.b64decode(s[len(_ENC_PREFIX):])
        return _VAULT_AEAD.decrypt(blob[:12], blob[12:], None).decode("utf-8")
    except Exception:
        return ""

def _enc_bytes(raw: bytes) -> bytes:
    if raw.startswith(_FILE_ENC_MAGIC):
        return raw
    nonce = secrets.token_bytes(12)
    return _FILE_ENC_MAGIC + nonce + _VAULT_AEAD.encrypt(nonce, raw, None)

def _dec_bytes(blob: bytes) -> bytes:
    if not blob.startswith(_FILE_ENC_MAGIC):
        return blob
    nonce = blob[len(_FILE_ENC_MAGIC):len(_FILE_ENC_MAGIC) + 12]
    ct = blob[len(_FILE_ENC_MAGIC) + 12:]
    return _VAULT_AEAD.decrypt(nonce, ct, None)

def _hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

def _validate_loopback_url(url: str, default_url: str) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme in ("http", "https") and parsed.hostname in ("127.0.0.1", "localhost", "::1"):
        return url.strip()
    return default_url

def _validate_gradium_url(url: str) -> str:
    default_url = "https://eu.api.gradium.ai/api/"
    parsed = urlparse((url or "").strip())
    if parsed.scheme == "https" and parsed.hostname and (parsed.hostname == "gradium.ai" or parsed.hostname.endswith(".gradium.ai")):
        return url.strip()
    return default_url

VONAGE_VERIFY_START_URL = "https://api.nexmo.com/verify/json"
VONAGE_VERIFY_CHECK_URL = "https://api.nexmo.com/verify/check/json"
VONAGE_VERIFY_CONTROL_URL = "https://api.nexmo.com/verify/control/json"
VONAGE_SMS_URL = "https://rest.nexmo.com/sms/json"
TWOFA_TTL_MINUTES = 5
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_PDF_PAGES = 50
MAX_RAW_TEXT_CHARS = 20_000
MAX_SEARCH_QUERY_CHARS = 300
MAX_AUDIT_LOG_BYTES = 5 * 1024 * 1024
ALLOWED_UPLOAD_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif", ".tif", ".tiff"}
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

TASK_PROMPT = json.loads((BASE_DIR.parent / "b2b-mailroom" / "job_description.json").read_text())["task_description"]
LLAMA_URL = _validate_loopback_url(os.environ.get("LLAMA_SERVER_URL", "http://127.0.0.1:8080/v1/chat/completions"), "http://127.0.0.1:8080/v1/chat/completions")
NLLB_NAME = "facebook/nllb-200-distilled-600M"
NLLB_REV = "f8d333a098d19b4fd9a8b18f94170487ad3f821d"
EMB_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
EMB_REV = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
LANG_MAP = {"de": "deu_Latn", "en": "eng_Latn", "tr": "tur_Latn", "az": "azj_Latn"}

app = FastAPI(title="FristGuard B2B Offline Mailroom", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

@app.middleware("http")
async def security_and_csrf_middleware(request: Request, call_next):
    # Enforce same-origin CSRF protection on all state-changing API requests
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/"):
        sec_fetch = (request.headers.get("sec-fetch-site") or "").strip().lower()
        if sec_fetch == "cross-site":
            return JSONResponse({"detail": "Cross-site state-changing request blocked"}, status_code=403)
        origin = (request.headers.get("origin") or "").strip()
        if origin:
            orig_host = (urlparse(origin).netloc or "").lower()
            req_host = (request.headers.get("host") or "").lower()
            loopback_ok = orig_host.split(":")[0] in ("127.0.0.1", "localhost") and req_host.split(":")[0] in ("127.0.0.1", "localhost")
            if orig_host != req_host and not loopback_ok:
                return JSONResponse({"detail": "Origin mismatch blocked"}, status_code=403)

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self' data:; connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
    )
    return response

_nllb_tok = _nllb_mod = _emb_tok = _emb_mod = None
_SLM_SEM = threading.Semaphore(2)
_OCR_SEM = threading.Semaphore(4)
_NLLB_LOCK = threading.Lock()
_EMB_LOCK = threading.Lock()
_DB_WRITE_LOCK = threading.Lock()
_CH_LOCK = threading.Lock()
_AUDIT_LOCK = threading.Lock()
_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: Dict[str, List[float]] = {}
_LOGIN_FAILS: Dict[str, List[float]] = {}

def _client_ip(request: Request) -> str:
    return (request.client.host if request.client and request.client.host else "local")[:64]

def _enforce_rate_limit(bucket_key: str, max_requests: int, window_seconds: int, detail: str = "Rate limit exceeded. Please slow down.") -> None:
    now = time.monotonic()
    cutoff = now - window_seconds
    with _RATE_LOCK:
        if len(_RATE_BUCKETS) > 10_000:
            _RATE_BUCKETS.clear()
        hits = [t for t in _RATE_BUCKETS.get(bucket_key, []) if t > cutoff]
        if len(hits) >= max_requests:
            _RATE_BUCKETS[bucket_key] = hits
            raise HTTPException(status_code=429, detail=detail, headers={"Retry-After": str(window_seconds)})
        hits.append(now)
        _RATE_BUCKETS[bucket_key] = hits

def _check_login_lockout(username: str) -> None:
    now = time.monotonic()
    cutoff = now - 300.0
    with _RATE_LOCK:
        fails = [t for t in _LOGIN_FAILS.get(username, []) if t > cutoff]
        _LOGIN_FAILS[username] = fails
        if len(fails) >= 6:
            raise HTTPException(status_code=429, detail="Account temporarily locked due to repeated failed sign-in attempts. Try again in 5 minutes.", headers={"Retry-After": "300"})

def _record_login_failure(username: str) -> None:
    now = time.monotonic()
    cutoff = now - 300.0
    with _RATE_LOCK:
        if len(_LOGIN_FAILS) > 5_000:
            _LOGIN_FAILS.clear()
        fails = [t for t in _LOGIN_FAILS.get(username, []) if t > cutoff]
        fails.append(now)
        _LOGIN_FAILS[username] = fails

def _clear_login_failures(username: str) -> None:
    with _RATE_LOCK:
        _LOGIN_FAILS.pop(username, None)

def _validate_id(val: str, label: str = "identifier") -> str:
    s = (val or "").strip()
    if not _SAFE_ID_RE.match(s):
        raise HTTPException(status_code=400, detail=f"Invalid {label}")
    return s

def _validate_upload_bytes(raw_bytes: bytes, ext: str) -> None:
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    if ext == ".pdf":
        if not raw_bytes[:1024].lstrip().startswith(b"%PDF-"):
            raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF document")
    elif ext == ".png":
        if not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(status_code=400, detail="Uploaded file is not a valid PNG image")
    elif ext in (".jpg", ".jpeg"):
        if not raw_bytes.startswith(b"\xff\xd8\xff"):
            raise HTTPException(status_code=400, detail="Uploaded file is not a valid JPEG image")
    elif ext == ".webp":
        if not (raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP"):
            raise HTTPException(status_code=400, detail="Uploaded file is not a valid WEBP image")
    elif ext in (".heic", ".heif"):
        if b"ftyp" not in raw_bytes[:32]:
            raise HTTPException(status_code=400, detail="Uploaded file is not a valid HEIC image")
    elif ext in (".tif", ".tiff"):
        if not (raw_bytes[:4] in (b"II*\x00", b"MM\x00*")):
            raise HTTPException(status_code=400, detail="Uploaded file is not a valid TIFF image")

def _ics_escape(val: Optional[str]) -> str:
    s = str(val or "").replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")[:240]

def record_audit(event: str, actor: str, role: str = "-", department: str = "-", detail: str = "") -> None:
    """Append an immutable compliance/RBAC audit record (queried offline via ClickHouse chDB)."""
    rec = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "event": str(event)[:48],
        "actor": str(actor or "system")[:48],
        "role": str(role or "-")[:24],
        "department": str(department or "-")[:24],
        "detail": str(detail or "")[:180],
    }
    try:
        with _AUDIT_LOCK:
            if AUDIT_LOG_PATH.exists() and AUDIT_LOG_PATH.stat().st_size > MAX_AUDIT_LOG_BYTES:
                AUDIT_LOG_PATH.replace(BASE_DIR / "audit_events.jsonl.1")
            with open(AUDIT_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            _chmod_owner_only(AUDIT_LOG_PATH, 0o600)
    except Exception:
        pass

def _ch_json_rows(sql: str) -> List[Dict[str, Any]]:
    if chdb is None:
        return []
    with _CH_LOCK:
        raw = chdb.query(sql, "JSON").bytes().decode("utf-8", errors="ignore")
    if not raw.strip():
        return []
    return json.loads(raw).get("data") or []

COOKIE_NAME = "fg_session"
SESSION_DAYS = 7
VALID_ROLES = {"admin", "mailroom", "user"}
VALID_DEPTS = {"all", "finance", "legal", "hr", "operations"}

def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"

def _verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, dk_hex = stored.split("$", 2)
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), n=16384, r=8, p=1, dklen=32)
        return hmac.compare_digest(dk.hex(), dk_hex)
    except Exception:
        return False

def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn

def init_db() -> None:
    conn = get_db()
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("""CREATE TABLE IF NOT EXISTS documents (
        id TEXT PRIMARY KEY, created_at TEXT, filename TEXT, ocr_text TEXT,
        doc_type TEXT, department TEXT, urgency TEXT, sender TEXT,
        reference_id TEXT, amount_due TEXT, iban TEXT, summary_en TEXT,
        translations_json TEXT, raw_json TEXT, embedding_json TEXT,
        slm_latency_ms INTEGER, model_source TEXT, created_by TEXT)""")
    try:
        conn.execute("ALTER TABLE documents ADD COLUMN created_by TEXT")
    except sqlite3.OperationalError:
        pass
    conn.execute("""CREATE TABLE IF NOT EXISTS tasks (
        id TEXT PRIMARY KEY, doc_id TEXT, due_date TEXT, task_text TEXT,
        task_translations_json TEXT, owner TEXT, sender TEXT,
        reference_id TEXT, amount_due TEXT, iban TEXT, status TEXT DEFAULT 'open',
        created_at TEXT DEFAULT '')""")
    conn.execute("""CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, full_name TEXT NOT NULL,
        password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user',
        department TEXT NOT NULL DEFAULT 'all', is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL, phone TEXT DEFAULT '', twofa_enabled INTEGER NOT NULL DEFAULT 0)""")
    for col_sql in (
        "ALTER TABLE users ADD COLUMN phone TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN twofa_enabled INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE tasks ADD COLUMN created_at TEXT DEFAULT ''",
    ):
        try:
            conn.execute(col_sql)
        except sqlite3.OperationalError:
            pass
    # Backfill created_at on any pre-existing tasks from their parent document (or today)
    conn.execute(
        """UPDATE tasks SET created_at = COALESCE(
            NULLIF((SELECT d.created_at FROM documents d WHERE d.id = tasks.doc_id), ''),
            ?
        ) WHERE created_at IS NULL OR created_at = ''""",
        (datetime.now().strftime("%Y-%m-%d %H:%M"),),
    )
    conn.execute("""CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY, user_id TEXT NOT NULL,
        created_at TEXT NOT NULL, expires_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS pending_2fa (
        challenge_id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
        vonage_request_id TEXT NOT NULL, phone_masked TEXT NOT NULL,
        expires_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_docs_dept ON documents(department, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_owner ON tasks(owner, status, due_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)")

    cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if cnt == 0:
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        starter_roles = [
            ("usr_admin", "admin", "Lukas Weber", "admin", "all"),
            ("usr_mailroom", "mailroom", "Aysel Mammadova", "mailroom", "all"),
            ("usr_finance", "finance", "Hannah Richter", "user", "finance"),
            ("usr_legal", "legal", "Dr. Jonas Becker", "user", "legal"),
            ("usr_hr", "hr", "Selin Kaya", "user", "hr"),
        ]
        cred_lines = ["# FristGuard Auto-Generated Local Credentials (chmod 600 — DO NOT COMMIT)\n"]
        for uid, uname, fname, role, dept in starter_roles:
            env_pwd = os.environ.get(f"FG_{uname.upper()}_PASSWORD", "").strip()
            pwd = env_pwd if len(env_pwd) >= 8 else secrets.token_urlsafe(12)
            conn.execute(
                "INSERT INTO users (id, username, full_name, password_hash, role, department, is_active, created_at) VALUES (?,?,?,?,?,?,1,?)",
                (uid, uname, fname, _hash_password(pwd), role, dept, now),
            )
            if not env_pwd:
                cred_lines.append(f"{uname}={pwd}\n")
        if len(cred_lines) > 1:
            fd = os.open(str(BOOTSTRAP_CREDS_PATH), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
            try:
                os.write(fd, "".join(cred_lines).encode("utf-8"))
            finally:
                os.close(fd)

    # Transparent one-time AES-256-GCM encryption migration for any legacy plaintext records/files at rest
    for r in conn.execute("SELECT id, ocr_text, sender, reference_id, iban, summary_en, translations_json, raw_json FROM documents").fetchall():
        vals = [r["ocr_text"], r["sender"], r["reference_id"], r["iban"], r["summary_en"], r["translations_json"], r["raw_json"]]
        if any(v and not str(v).startswith(_ENC_PREFIX) for v in vals):
            conn.execute(
                """UPDATE documents SET ocr_text=?, sender=?, reference_id=?, iban=?,
                   summary_en=?, translations_json=?, raw_json=? WHERE id=?""",
                (_enc_str(r["ocr_text"]), _enc_str(r["sender"]), _enc_str(r["reference_id"]), _enc_str(r["iban"]),
                 _enc_str(r["summary_en"]), _enc_str(r["translations_json"]), _enc_str(r["raw_json"]), r["id"]),
            )
    for r in conn.execute("SELECT id, task_text, task_translations_json, sender, reference_id, iban FROM tasks").fetchall():
        vals = [r["task_text"], r["task_translations_json"], r["sender"], r["reference_id"], r["iban"]]
        if any(v and not str(v).startswith(_ENC_PREFIX) for v in vals):
            conn.execute(
                """UPDATE tasks SET task_text=?, task_translations_json=?, sender=?,
                   reference_id=?, iban=? WHERE id=?""",
                (_enc_str(r["task_text"]), _enc_str(r["task_translations_json"]), _enc_str(r["sender"]),
                 _enc_str(r["reference_id"]), _enc_str(r["iban"]), r["id"]),
            )
    for r in conn.execute("SELECT id, phone FROM users WHERE phone IS NOT NULL AND phone != ''").fetchall():
        if not str(r["phone"]).startswith(_ENC_PREFIX):
            conn.execute("UPDATE users SET phone=? WHERE id=?", (_enc_str(r["phone"]), r["id"]))
    conn.commit(); conn.close()

    _chmod_owner_only(DB_PATH, 0o600)
    _chmod_owner_only(VAULT_KEY_PATH, 0o600)
    _chmod_owner_only(AUDIT_LOG_PATH, 0o600)
    for f in UPLOAD_DIR.iterdir():
        if f.is_file() and f.name != ".gitkeep":
            try:
                raw_b = f.read_bytes()
                if raw_b and not raw_b.startswith(_FILE_ENC_MAGIC):
                    f.write_bytes(_enc_bytes(raw_b))
                _chmod_owner_only(f, 0o600)
            except OSError:
                pass

init_db()

def _normalize_phone(raw: str) -> str:
    digits = re.sub(r"[^0-9]", "", (raw or "").strip())
    if digits.startswith("00"):
        digits = digits[2:]
    return digits

def _mask_phone(digits: str) -> str:
    d = _normalize_phone(digits)
    if len(d) < 4:
        return ""
    return f"+••• •••• {d[-4:]}"

def _vonage_creds() -> tuple[str, str, str]:
    return (
        os.environ.get("VONAGE_API_KEY", "").strip(),
        os.environ.get("VONAGE_API_SECRET", "").strip(),
        os.environ.get("VONAGE_BRAND", "FristGuard").strip() or "FristGuard",
    )

def _vonage_configured() -> bool:
    k, s, _ = _vonage_creds()
    return bool(k and s)

def _gradium_configured() -> bool:
    return _GRADIUM_AVAILABLE and bool(os.environ.get("GRADIUM_API_KEY", "").strip())

def _vonage_cancel_verify(request_id: str) -> None:
    api_key, api_secret, _ = _vonage_creds()
    clean_req = re.sub(r"[^A-Za-z0-9_-]", "", request_id or "")
    if not (api_key and api_secret and clean_req):
        return
    try:
        with httpx.Client(timeout=10.0) as client:
            client.post(
                VONAGE_VERIFY_CONTROL_URL,
                data={"api_key": api_key, "api_secret": api_secret, "request_id": clean_req, "cmd": "cancel"},
            )
    except Exception:
        pass

def _vonage_start_verify(phone_digits: str) -> str:
    api_key, api_secret, brand = _vonage_creds()
    if not (api_key and api_secret):
        raise HTTPException(503, "Vonage 2FA is enabled on this account, but VONAGE_API_KEY / VONAGE_API_SECRET are not configured in .env")
    form = {
        "api_key": api_key,
        "api_secret": api_secret,
        "number": phone_digits,
        "brand": brand[:18],
        "code_length": "6",
        "workflow_id": "6",  # SMS-only 6-digit OTP
    }
    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.post(VONAGE_VERIFY_START_URL, data=form)
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        status = str(body.get("status", ""))
        if r.status_code == 200 and status == "0" and body.get("request_id"):
            return str(body["request_id"])
        if r.status_code == 200 and status == "10" and body.get("request_id"):
            # Reuse the active SMS OTP already sent to this phone so the user can enter it immediately
            return str(body["request_id"])
        err_text = body.get("error_text") or f"Vonage Verify HTTP {r.status_code}"
        if status == "10":
            raise HTTPException(429, "A verification SMS was already sent to this number. Check your phone or wait 30 seconds.")
        if status == "29":
            raise HTTPException(400, "Vonage trial account: add this phone number under Test Numbers in your Vonage Dashboard first.")
        raise HTTPException(502, f"Vonage Verify error: {err_text}")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502, "Could not reach Vonage Verify API")

def _vonage_check_verify(request_id: str, code: str) -> bool:
    api_key, api_secret, _ = _vonage_creds()
    if not (api_key and api_secret):
        raise HTTPException(503, "Vonage credentials are not configured")
    clean_req = re.sub(r"[^A-Za-z0-9_-]", "", request_id or "")
    if not clean_req:
        return False
    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.post(
                VONAGE_VERIFY_CHECK_URL,
                data={"api_key": api_key, "api_secret": api_secret, "request_id": clean_req, "code": code.strip()},
            )
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        status = str(body.get("status", ""))
        if r.status_code == 200 and status == "0":
            return True
        if status == "16":
            return False
        if status == "17":
            raise HTTPException(429, "Too many invalid attempts. Please request a new code.")
        if status == "6":
            raise HTTPException(410, "Verification code expired. Please request a new code.")
        raise HTTPException(502, body.get("error_text") or "Vonage verification check failed")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502, "Could not reach Vonage Verify API")

def _vonage_send_zero_pii_sms(phone_digits: str, text: str) -> Dict[str, Any]:
    api_key, api_secret, brand = _vonage_creds()
    if not (api_key and api_secret):
        raise HTTPException(503, "Set VONAGE_API_KEY and VONAGE_API_SECRET in .env to send Vonage SMS alerts")
    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.post(
                VONAGE_SMS_URL,
                data={"api_key": api_key, "api_secret": api_secret, "from": brand[:11], "to": phone_digits, "text": text},
            )
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        msgs = body.get("messages") or []
        if msgs and str(msgs[0].get("status")) == "0":
            return {"message_id": msgs[0].get("message-id")}
        err_txt = (msgs[0].get("error-text") if msgs else None) or "Vonage SMS dispatch failed"
        raise HTTPException(502, f"Vonage SMS error: {err_txt}")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502, "Could not reach Vonage SMS API")

def _public_user(row: sqlite3.Row) -> Dict[str, Any]:
    keys = row.keys()
    phone = _dec_str(row["phone"]) if "phone" in keys and row["phone"] else ""
    twofa = bool(row["twofa_enabled"]) if "twofa_enabled" in keys else False
    return {
        "id": row["id"],
        "username": row["username"],
        "full_name": row["full_name"],
        "role": row["role"],
        "department": row["department"],
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
        "twofa_enabled": twofa,
        "phone_masked": _mask_phone(phone) if phone else "",
    }

def get_current_user(request: Request) -> Dict[str, Any]:
    token = request.cookies.get(COOKIE_NAME) or request.headers.get("X-Session-Token")
    if not token or len(token) > 256:
        raise HTTPException(status_code=401, detail="Authentication required")
    tok_hash = _hash_session_token(token)
    now_iso = datetime.now().isoformat()
    conn = get_db()
    row = conn.execute(
        """SELECT u.* FROM sessions s JOIN users u ON s.user_id = u.id
           WHERE s.token = ? AND s.expires_at > ? AND u.is_active = 1""",
        (tok_hash, now_iso),
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=401, detail="Session expired or invalid")
    return _public_user(row)

def require_admin(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return user

def _has_all_dept_access(user: Dict[str, Any]) -> bool:
    return user["role"] in ("admin", "mailroom") or user["department"] == "all"

def _effective_dept(user: Dict[str, Any], requested: Optional[str]) -> Optional[str]:
    if _has_all_dept_access(user):
        if requested and requested.lower() != "all":
            clean = requested.strip().lower()
            if clean not in VALID_DEPTS:
                raise HTTPException(status_code=400, detail="Invalid department filter")
            return clean
        return None
    return user["department"].lower()

def _assert_dept_access(user: Dict[str, Any], dept: Optional[str]) -> None:
    if _has_all_dept_access(user):
        return
    if (dept or "").lower() != user["department"].lower():
        raise HTTPException(status_code=403, detail="Access restricted to your department")

def load_nllb():
    global _nllb_tok, _nllb_mod
    if _nllb_mod is None:
        _nllb_tok = AutoTokenizer.from_pretrained(NLLB_NAME, revision=NLLB_REV, local_files_only=True, trust_remote_code=False)
        _nllb_mod = AutoModelForSeq2SeqLM.from_pretrained(NLLB_NAME, revision=NLLB_REV, local_files_only=True, trust_remote_code=False).to("cpu")
        _nllb_mod.eval()
    return _nllb_tok, _nllb_mod

def load_emb():
    global _emb_tok, _emb_mod
    if _emb_mod is None:
        _emb_tok = AutoTokenizer.from_pretrained(EMB_NAME, revision=EMB_REV, local_files_only=True, trust_remote_code=False)
        _emb_mod = AutoModel.from_pretrained(EMB_NAME, revision=EMB_REV, local_files_only=True, trust_remote_code=False, use_safetensors=True).to("cpu")
        _emb_mod.eval()
    return _emb_tok, _emb_mod

def detect_src(text: str) -> str:
    low = text.lower()
    if any(w in low for w in ["ç", "ğ", "ş", "ı", "ödeme", "tarih", "fatura", "gümrük", "lütfen"]): return "tur_Latn"
    if any(w in low for w in ["ä", "ö", "ü", "ß", "bitte", "mahnung", "finanzamt", "betrag", "frist", "zahlbar", "bezirksamt", "sehr geehrte"]): return "deu_Latn"
    return "eng_Latn"

def clean_ocr(text: str) -> str:
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if len(ln) > 2]
    return "\n".join(lines[:35])

def translate_batch(texts: List[str], src_lang: str, tgt_lang: str) -> List[str]:
    if not texts:
        return []
    if src_lang == tgt_lang:
        return list(texts)
    non_empty_idx = [i for i, t in enumerate(texts) if t and t.strip()]
    if not non_empty_idx:
        return list(texts)
    batch_in = [texts[i].strip()[:400] for i in non_empty_idx]
    with _NLLB_LOCK:
        try:
            tok, mod = load_nllb()
        except Exception:
            return list(texts)
        tok.src_lang = src_lang
        forced_id = tok.convert_tokens_to_ids(tgt_lang)
        with torch.inference_mode():
            inp = tok(batch_in, return_tensors="pt", padding=True, truncation=True, max_length=180)
            gen = mod.generate(
                **inp,
                forced_bos_token_id=forced_id,
                max_new_tokens=180,
                num_beams=1,
                do_sample=False,
                no_repeat_ngram_size=3,
                repetition_penalty=1.25,
            )
            decoded = tok.batch_decode(gen, skip_special_tokens=True)
    out = list(texts)
    for idx, val in zip(non_empty_idx, decoded):
        out[idx] = val
    return out

def translate_text(text: str, src_lang: str, tgt_lang: str) -> str:
    if not text or not text.strip(): return ""
    if src_lang == tgt_lang: return text
    lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) > 2][:30]
    chunks, cur = [], ""
    for ln in lines:
        if len(cur) + len(ln) > 220 and cur:
            chunks.append(cur); cur = ln
        else:
            cur = (cur + "\n" + ln).strip() if cur else ln
    if cur: chunks.append(cur)
    if not chunks: return text
    return "\n".join(translate_batch(chunks, src_lang, tgt_lang))

def compute_embedding(text: str) -> List[float]:
    with _EMB_LOCK:
        try:
            tok, mod = load_emb()
            with torch.inference_mode():
                enc = tok(text[:800], padding=True, truncation=True, return_tensors="pt")
                out = mod(**enc)
                mask = enc["attention_mask"].unsqueeze(-1).expand(out.last_hidden_state.size()).float()
                pooled = torch.sum(out.last_hidden_state * mask, 1) / torch.clamp(mask.sum(1), min=1e-9)
                return torch.nn.functional.normalize(pooled, p=2, dim=1)[0].tolist()
        except Exception:
            return []

def ocr_file(raw_bytes: bytes, filename: str) -> str:
    with _OCR_SEM:
        if filename.lower().endswith(".pdf"):
            doc = fitz.open(stream=raw_bytes, filetype="pdf")
            try:
                if len(doc) > MAX_PDF_PAGES:
                    raise HTTPException(status_code=413, detail=f"PDF exceeds {MAX_PDF_PAGES}-page safety limit")
                parts = []
                for page in doc[:2]:
                    txt = page.get_text().strip()
                    if len(txt) > 30:
                        parts.append(txt)
                    else:
                        pix = page.get_pixmap(dpi=140)
                        img = ImageOps.exif_transpose(Image.open(io.BytesIO(pix.tobytes("png")))).convert("L")
                        parts.append(pytesseract.image_to_string(img, lang="deu+eng+tur"))
                return clean_ocr("\n".join(parts))
            finally:
                doc.close()
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw_bytes))).convert("L")
        img.thumbnail((1400, 1400))
        try:
            raw = pytesseract.image_to_string(img, lang="deu+eng+tur")
        except Exception:
            raw = pytesseract.image_to_string(img, lang="deu+eng")
        return clean_ocr(raw)

def fallback_extract(text: str) -> Dict[str, Any]:
    low = text.lower()
    dept = "finance" if any(k in low for k in ["finanzamt", "steuer", "mahnung", "iban", "eur", "invoice", "fatura"]) else ("legal" if any(k in low for k in ["kündigung", "klage", "dsgvo", "contract"]) else ("hr" if any(k in low for k in ["einwanderung", "ausländerbehörde", "aok"]) else "operations"))
    iban_m = re.search(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,26}\b", text)
    amt_m = re.search(r"(\d[\d\.,]*)\s*(EUR|USD|GBP|€)", text)
    date_m = re.search(r"\b(\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})\b", text)
    dls = []
    if date_m and not any(x in low for x in ["keine zahlung", "keine aktion", "lastschrift"]):
        rd = date_m.group(1)
        dls.append({"date": rd if "-" in rd else f"{rd[6:10]}-{rd[3:5]}-{rd[0:2]}", "task": "Review letter requirement", "owner": dept})
    return {"doc_type": "other", "route_to_department": dept, "urgency": "high",
            "sender": text.splitlines()[0].split("|")[0].strip()[:60] if text.strip() else "Unknown",
            "reference_id": None, "amount_due": f"{amt_m.group(1)} {amt_m.group(2)}" if amt_m else None,
            "iban": iban_m.group(0) if iban_m else None, "deadlines": dls, "summary_en": "Preview extraction."}

def apply_routing_policy(data: Dict[str, Any], ocr_text: str) -> Dict[str, Any]:
    """Transparent company routing guardrails for borderline B2B letters."""
    if not isinstance(data, dict):
        return data
    low = f"{data.get('sender') or ''} {ocr_text or ''}".lower()
    doc_type = (data.get("doc_type") or "other").lower()
    cur_dept = (data.get("route_to_department") or "operations").lower()
    has_amt = bool(data.get("amount_due"))
    has_iban = bool(data.get("iban"))
    new_dept = cur_dept

    # 1. Law firms, court proceedings, GDPR / trade authority notices -> LEGAL (unless direct payable invoice Mahnung)
    legal_markers = (
        "kanzlei", "rechtsanwalt", "rechtsanwälte", "kündigungsschutzklage",
        "gerichtstermin", "güteverhandlung", "verteidigungsanzeige", "forderungseinzug",
        "abmahnung", "unterlassung", "gewerbeamt", "dsgvo", "gdpr", "klage",
    )
    hr_markers = (
        "ausländerbehörde", "aufenthaltstitel", "arbeitserlaubnis", "barmer", "aok ",
        "techniker krankenkasse", "krankenkasse", "sozialversicherungsbeiträge",
        "rentenversicherung", "betriebsprüfung",
    )
    finance_markers = (
        "finanzamt", "steuernummer", "umsatzsteuer", "lohnsteuer", "vattenfall",
        "sparkasse", "commerzbank", "deutsche bank", "hdi versicherung", "allianz", "gema",
    )
    ops_markers = (
        "tüv", "zollamt", "ups supply chain", "dhl express", "garanti kapsamı",
        "garantie", "inspektion", "wartung", "sevkiyat",
    )

    if any(k in low for k in legal_markers) and not (has_amt and has_iban and doc_type == "invoice_mahnung"):
        new_dept = "legal"
    elif doc_type == "hr_permit" or any(k in low for k in hr_markers):
        new_dept = "hr"
    elif doc_type in ("tax", "utility", "bank", "insurance") or any(k in low for k in finance_markers):
        new_dept = "finance"
    elif any(k in low for k in ops_markers) and not has_amt:
        new_dept = "operations"

    if new_dept != cur_dept:
        data["route_to_department"] = new_dept
        for dl in data.get("deadlines") or []:
            if isinstance(dl, dict) and (dl.get("owner") or "").lower() in ("", cur_dept):
                dl["owner"] = new_dept
    return data

def extract_with_slm(ocr_text: str) -> Dict[str, Any]:
    payload = {"model": "local-slm", "messages": [{"role": "system", "content": TASK_PROMPT}, {"role": "user", "content": ocr_text[:2500]}], "temperature": 0.0, "max_tokens": 400}
    with _SLM_SEM:
        t0 = time.perf_counter()
        try:
            with httpx.Client(timeout=45.0) as client:
                r = client.post(LLAMA_URL, json=payload); r.raise_for_status()
                c = r.json()["choices"][0]["message"]["content"].strip()
                c = re.sub(r"<think>.*?</think>", "", c, flags=re.DOTALL).strip()
                c = re.sub(r"^```(?:json)?\s*|\s*```$", "", c, flags=re.DOTALL).strip()
                parsed = apply_routing_policy(json.loads(c), ocr_text)
                return {"data": parsed, "latency_ms": int((time.perf_counter() - t0) * 1000), "source": "Local Fine-Tuned SLM (Qwen3.5-2B Iter 2 • 92.3%)"}
        except Exception:
            return {"data": apply_routing_policy(fallback_extract(ocr_text), ocr_text), "latency_ms": int((time.perf_counter() - t0) * 1000), "source": "Offline Fallback"}

@app.get("/health")
def health() -> Dict[str, Any]:
    """Minimal unauthenticated liveness probe (zero internal telemetry disclosed)."""
    return {"status": "ok"}

@app.get("/api/status")
def system_status(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    slm_ok = False
    try:
        with httpx.Client(timeout=1.0) as c:
            slm_ok = c.get("http://127.0.0.1:8080/health").status_code == 200
    except Exception:
        pass
    base = {"ocr": True, "slm_server": slm_ok, "encryption_at_rest": "AES-256-GCM"}
    if user["role"] != "admin":
        return base
    vault_bytes = (DB_PATH.stat().st_size if DB_PATH.exists() else 0) + sum(
        f.stat().st_size for f in UPLOAD_DIR.iterdir() if f.is_file()
    )
    base.update({
        "offline_translator_cached": (Path.home() / ".cache" / "huggingface").exists(),
        "vault_bytes": vault_bytes,
        "clickhouse": chdb is not None,
        "clickhouse_version": _CH_ENGINE_VER,
        "chdb_version": _CHDB_VER,
        "vonage_2fa_configured": _vonage_configured(),
        "gradium_configured": _gradium_configured(),
    })
    return base

def _issue_session_response(row: sqlite3.Row, audit_event: str = "login_success", audit_detail: str = "Local scrypt session issued") -> JSONResponse:
    token = secrets.token_urlsafe(32)
    tok_hash = _hash_session_token(token)
    now = datetime.now()
    expires = now + timedelta(days=SESSION_DAYS)
    with _DB_WRITE_LOCK:
        conn = get_db()
        conn.execute(
            "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?,?,?,?)",
            (tok_hash, row["id"], now.isoformat(), expires.isoformat()),
        )
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now.isoformat(),))
        conn.commit()
        conn.close()
    record_audit(audit_event, row["username"], row["role"], row["department"], audit_detail)
    resp = JSONResponse({"user": _public_user(row), "requires_2fa": False})
    resp.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        secure=os.environ.get("COOKIE_SECURE", "0") == "1",
        samesite="strict",
        max_age=SESSION_DAYS * 86400,
        path="/",
    )
    return resp

@app.post("/api/auth/login")
def auth_login(request: Request, username: str = Form(...), password: str = Form(...)) -> JSONResponse:
    _enforce_rate_limit(f"login:{_client_ip(request)}", 15, 60, "Too many sign-in attempts. Please wait a minute.")
    if len(username) > 64 or len(password) > 128:
        raise HTTPException(status_code=400, detail="Invalid credentials length")
    uname = username.strip().lower()
    _check_login_lockout(uname)
    conn = get_db()
    row = conn.execute("SELECT * FROM users WHERE LOWER(username)=?", (uname,)).fetchone()
    conn.close()
    if not row or not row["is_active"] or not _verify_password(password, row["password_hash"]):
        _record_login_failure(uname)
        record_audit("login_failed", uname or "unknown", "-", "-", "Invalid credentials")
        raise HTTPException(status_code=401, detail="Invalid username or password")
    _clear_login_failures(uname)

    # Vonage Verify ("Lock It Down with 2FA") step when enabled on this account
    decrypted_phone = _dec_str(row["phone"]) if row["phone"] else ""
    if bool(row["twofa_enabled"]) and decrypted_phone:
        phone_digits = _normalize_phone(decrypted_phone)
        conn_old = get_db()
        old_rows = conn_old.execute("SELECT vonage_request_id FROM pending_2fa WHERE user_id = ?", (row["id"],)).fetchall()
        conn_old.close()
        for old_r in old_rows:
            if old_r["vonage_request_id"]:
                _vonage_cancel_verify(_dec_str(old_r["vonage_request_id"]) or "")
        req_id = _vonage_start_verify(phone_digits)
        challenge_id = "2fa_" + secrets.token_urlsafe(24)
        masked = _mask_phone(phone_digits)
        now = datetime.now()
        exp = now + timedelta(minutes=TWOFA_TTL_MINUTES)
        with _DB_WRITE_LOCK:
            conn = get_db()
            conn.execute("DELETE FROM pending_2fa WHERE expires_at <= ? OR user_id = ?", (now.isoformat(), row["id"]))
            conn.execute(
                "INSERT INTO pending_2fa (challenge_id, user_id, vonage_request_id, phone_masked, expires_at) VALUES (?,?,?,?,?)",
                (challenge_id, row["id"], _enc_str(req_id), masked, exp.isoformat()),
            )
            conn.commit()
            conn.close()
        record_audit("login_2fa_challenge", row["username"], row["role"], row["department"], f"Vonage Verify SMS sent to {masked}")
        return JSONResponse({
            "requires_2fa": True,
            "challenge_id": challenge_id,
            "phone_masked": masked,
            "channel": "Vonage Verify v2 SMS",
        })

    return _issue_session_response(row)

@app.post("/api/auth/verify-2fa")
def auth_verify_2fa(request: Request, challenge_id: str = Form(...), code: str = Form(...)) -> JSONResponse:
    _enforce_rate_limit(f"2fa_verify:{_client_ip(request)}", 8, 60, "Too many 2FA attempts. Please wait a minute.")
    cid = _validate_id(challenge_id, "challenge_id")
    clean_code = re.sub(r"[^0-9]", "", code or "")
    if len(clean_code) < 4 or len(clean_code) > 10:
        raise HTTPException(400, "Enter the numeric verification code from SMS")
    now_iso = datetime.now().isoformat()
    conn = get_db()
    ch = conn.execute("SELECT * FROM pending_2fa WHERE challenge_id=?", (cid,)).fetchone()
    if not ch or ch["expires_at"] <= now_iso:
        conn.close()
        raise HTTPException(410, "2FA challenge expired. Please sign in again.")
    user_row = conn.execute("SELECT * FROM users WHERE id=? AND is_active=1", (ch["user_id"],)).fetchone()
    conn.close()
    if not user_row:
        raise HTTPException(401, "Account inactive")

    ok = _vonage_check_verify(_dec_str(ch["vonage_request_id"]) or "", clean_code)
    if not ok:
        record_audit("login_2fa_failed", user_row["username"], user_row["role"], user_row["department"], "Invalid Vonage OTP code")
        raise HTTPException(401, "Invalid verification code. Please try again.")

    with _DB_WRITE_LOCK:
        conn = get_db()
        conn.execute("DELETE FROM pending_2fa WHERE challenge_id=?", (ch["challenge_id"],))
        conn.commit()
        conn.close()
    return _issue_session_response(user_row, "login_2fa_verified", f"Vonage Verify v2 SMS verified ({ch['phone_masked']})")

@app.post("/api/auth/resend-2fa")
def auth_resend_2fa(request: Request, challenge_id: str = Form(...)) -> Dict[str, Any]:
    _enforce_rate_limit(f"2fa_resend:{_client_ip(request)}", 3, 60, "Please wait before requesting another SMS code.")
    cid = _validate_id(challenge_id, "challenge_id")
    conn = get_db()
    ch = conn.execute("SELECT * FROM pending_2fa WHERE challenge_id=?", (cid,)).fetchone()
    if not ch:
        conn.close()
        raise HTTPException(404, "2FA challenge not found. Please sign in again.")
    user_row = conn.execute("SELECT * FROM users WHERE id=? AND is_active=1", (ch["user_id"],)).fetchone()
    conn.close()
    dec_phone = _dec_str(user_row["phone"]) if user_row and user_row["phone"] else ""
    if not user_row or not dec_phone:
        raise HTTPException(400, "No phone registered for 2FA")
    phone_digits = _normalize_phone(dec_phone)
    old_req = _dec_str(ch["vonage_request_id"]) if ch["vonage_request_id"] else ""
    if old_req:
        _vonage_cancel_verify(old_req)
    new_req_id = _vonage_start_verify(phone_digits)
    exp = datetime.now() + timedelta(minutes=TWOFA_TTL_MINUTES)
    with _DB_WRITE_LOCK:
        conn = get_db()
        conn.execute(
            "UPDATE pending_2fa SET vonage_request_id=?, expires_at=? WHERE challenge_id=?",
            (_enc_str(new_req_id), exp.isoformat(), ch["challenge_id"]),
        )
        conn.commit()
        conn.close()
    record_audit("login_2fa_resend", user_row["username"], user_row["role"], user_row["department"], f"Resent SMS to {ch['phone_masked']}")
    return {"ok": True, "phone_masked": ch["phone_masked"]}

@app.post("/api/auth/logout")
def auth_logout(request: Request) -> JSONResponse:
    token = request.cookies.get(COOKIE_NAME) or request.headers.get("X-Session-Token")
    if token and len(token) <= 256:
        tok_hash = _hash_session_token(token)
        with _DB_WRITE_LOCK:
            conn = get_db()
            u = conn.execute("SELECT u.username, u.role, u.department FROM sessions s JOIN users u ON s.user_id=u.id WHERE s.token=?", (tok_hash,)).fetchone()
            conn.execute("DELETE FROM sessions WHERE token=?", (tok_hash,))
            conn.commit()
            conn.close()
        if u:
            record_audit("logout", u["username"], u["role"], u["department"], "Session terminated")
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp

@app.get("/api/auth/me")
def auth_me(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {"user": user}

@app.get("/api/admin/users")
def admin_list_users(_: Dict[str, Any] = Depends(require_admin)) -> List[Dict[str, Any]]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM users ORDER BY CASE role WHEN 'admin' THEN 0 WHEN 'mailroom' THEN 1 ELSE 2 END, username ASC LIMIT 200").fetchall()
    conn.close()
    return [_public_user(r) for r in rows]

@app.post("/api/admin/users")
def admin_create_user(
    username: str = Form(...),
    full_name: str = Form(...),
    password: str = Form(...),
    role: str = Form("user"),
    department: str = Form("finance"),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    _enforce_rate_limit(f"admin:{admin['id']}", 30, 60)
    uname = re.sub(r"[^a-z0-9._-]", "", username.strip().lower())
    fname = full_name.strip()[:80]
    if len(uname) < 2 or len(uname) > 32 or not fname or len(password) < 8 or len(password) > 128:
        raise HTTPException(400, "Username (2-32 chars), full name, and strong password (8-128 chars) are required")
    clean_role = role.strip().lower()
    clean_dept = department.strip().lower()
    if clean_role not in VALID_ROLES:
        raise HTTPException(400, "Invalid role")
    if clean_role in ("admin", "mailroom"):
        clean_dept = "all"
    elif clean_dept not in VALID_DEPTS:
        raise HTTPException(400, "Invalid department")
    uid = "usr_" + uuid.uuid4().hex[:8]
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with _DB_WRITE_LOCK:
        conn = get_db()
        try:
            conn.execute(
                "INSERT INTO users (id, username, full_name, password_hash, role, department, is_active, created_at) VALUES (?,?,?,?,?,?,1,?)",
                (uid, uname, fname, _hash_password(password), clean_role, clean_dept, now),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        except sqlite3.IntegrityError:
            conn.close()
            raise HTTPException(409, f"Username '{uname}' already exists")
        conn.close()
    record_audit("admin_user_created", admin["username"], admin["role"], "all", f"Created @{uname} ({clean_role}/{clean_dept})")
    return _public_user(row)

@app.post("/api/admin/users/{user_id}/toggle")
def admin_toggle_user(user_id: str, admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    _enforce_rate_limit(f"admin:{admin['id']}", 30, 60)
    uid = _validate_id(user_id, "user_id")
    if uid == admin["id"]:
        raise HTTPException(400, "You cannot disable your own admin account")
    with _DB_WRITE_LOCK:
        conn = get_db()
        r = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not r:
            conn.close()
            raise HTTPException(404)
        new_active = 0 if r["is_active"] else 1
        conn.execute("UPDATE users SET is_active=? WHERE id=?", (new_active, uid))
        if not new_active:
            conn.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        conn.commit()
        conn.close()
    record_audit("admin_user_toggled", admin["username"], admin["role"], "all", f"@{r['username']} active={bool(new_active)}")
    return {"id": uid, "is_active": bool(new_active)}

@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(user_id: str, admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    _enforce_rate_limit(f"admin:{admin['id']}", 30, 60)
    uid = _validate_id(user_id, "user_id")
    if uid == admin["id"]:
        raise HTTPException(400, "You cannot delete your own admin account")
    with _DB_WRITE_LOCK:
        conn = get_db()
        conn.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        cur = conn.execute("DELETE FROM users WHERE id=?", (uid,))
        conn.commit()
        conn.close()
    if cur.rowcount == 0:
        raise HTTPException(404)
    record_audit("admin_user_deleted", admin["username"], admin["role"], "all", f"Deleted user_id={uid}")
    return {"deleted": True, "id": uid}

@app.post("/api/admin/users/{user_id}/2fa")
def admin_configure_user_2fa(
    user_id: str,
    enabled: int = Form(...),
    phone: str = Form(""),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    _enforce_rate_limit(f"admin:{admin['id']}", 30, 60)
    uid = _validate_id(user_id, "user_id")
    enable_flag = 1 if int(enabled) else 0
    digits = _normalize_phone(phone)
    if enable_flag:
        if digits and (len(digits) < 8 or len(digits) > 15):
            raise HTTPException(400, "Enter a valid international phone number (8-15 digits, e.g. +491701234567)")
        if not _vonage_configured():
            raise HTTPException(503, "Set VONAGE_API_KEY and VONAGE_API_SECRET in .env first to enable Vonage 2FA")
    with _DB_WRITE_LOCK:
        conn = get_db()
        r = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not r:
            conn.close()
            raise HTTPException(404)
        existing_phone = _dec_str(r["phone"]) if r["phone"] else ""
        final_phone = digits if digits else existing_phone
        if enable_flag and (len(final_phone) < 8 or len(final_phone) > 15):
            conn.close()
            raise HTTPException(400, "Valid international phone number required to enable 2FA")
        conn.execute("UPDATE users SET phone=?, twofa_enabled=? WHERE id=?", (_enc_str(final_phone) if final_phone else "", enable_flag, uid))
        conn.commit()
        updated = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        conn.close()
    record_audit(
        "admin_2fa_updated",
        admin["username"],
        admin["role"],
        "all",
        f"@{updated['username']} Vonage 2FA={'ON' if enable_flag else 'OFF'} ({_mask_phone(final_phone)})",
    )
    return _public_user(updated)

def _build_executive_briefing(user: Dict[str, Any], scope: str = "all", lang: str = "en") -> Dict[str, Any]:
    """Compute RBAC-scoped, strictly Zero-PII executive mailroom metrics & briefing scripts."""
    eff_dept = _effective_dept(user, None)
    today_str = datetime.now().strftime("%Y-%m-%d")
    urgent_cutoff = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")

    conn = get_db()
    if eff_dept:
        all_docs_rows = conn.execute("SELECT id, created_at, department, urgency, amount_due, doc_type FROM documents WHERE LOWER(department)=LOWER(?)", (eff_dept,)).fetchall()
        task_rows = conn.execute("SELECT due_date, owner, status FROM tasks WHERE LOWER(owner)=LOWER(?)", (eff_dept,)).fetchall()
    else:
        all_docs_rows = conn.execute("SELECT id, created_at, department, urgency, amount_due, doc_type FROM documents").fetchall()
        task_rows = conn.execute("SELECT due_date, owner, status FROM tasks").fetchall()
    conn.close()

    if scope == "today":
        docs_rows = [r for r in all_docs_rows if (r["created_at"] or "").startswith(today_str)]
        used_scope = "today" if docs_rows else "all"
        if not docs_rows:
            docs_rows = all_docs_rows
    else:
        docs_rows = all_docs_rows
        used_scope = "all"

    total_docs = len(docs_rows)
    crit_cnt = sum(1 for r in docs_rows if (r["urgency"] or "").lower() == "critical")
    high_cnt = sum(1 for r in docs_rows if (r["urgency"] or "").lower() == "high")
    norm_cnt = max(0, total_docs - crit_cnt - high_cnt)

    dept_counts: Dict[str, int] = {}
    eur_total = 0.0
    for r in docs_rows:
        d = (r["department"] or "operations").lower()
        dept_counts[d] = dept_counts.get(d, 0) + 1
        amt_str = r["amount_due"] or ""
        m = re.search(r"([0-9]+(?:\.[0-9]+)?)", amt_str.replace(",", "."))
        if m and ("eur" in amt_str.lower() or "€" in amt_str or amt_str.strip()):
            try:
                eur_total += float(m.group(1))
            except ValueError:
                pass
    eur_total = round(eur_total, 2)

    open_tasks = [t for t in task_rows if (t["status"] or "open") != "done"]
    overdue_tasks = [t for t in open_tasks if t["due_date"] and len(t["due_date"]) == 10 and t["due_date"] < today_str]
    urgent_48h_tasks = [t for t in open_tasks if t["due_date"] and len(t["due_date"]) == 10 and t["due_date"] <= urgent_cutoff]
    dated_open = sorted((t for t in open_tasks if t["due_date"] and len(t["due_date"]) == 10), key=lambda x: x["due_date"])
    earliest_due = dated_open[0]["due_date"] if dated_open else None
    earliest_dept = (dated_open[0]["owner"] or "operations").upper() if dated_open else None

    sorted_depts = sorted(dept_counts.items(), key=lambda kv: kv[1], reverse=True)
    top_dept_name = sorted_depts[0][0].upper() if sorted_depts else "OPERATIONS"
    scope_label_en = f"your {eff_dept.upper()} queue" if eff_dept else "Nordstern Mailroom"
    scope_label_de = f"Ihre {eff_dept.upper()}-Abteilung" if eff_dept else "die Nordstern-Poststelle"
    scope_label_tr = f"{eff_dept.upper()} departmanınız" if eff_dept else "Nordstern Posta Odası"
    scope_label_az = f"{eff_dept.upper()} şöbəniz" if eff_dept else "Nordstern Poçt Mərkəzi"

    if total_docs == 0:
        scripts = {
            "en": f"Executive briefing for {scope_label_en}. There are currently zero archived letters and zero open deadline tasks. Your mailroom is completely clear.",
            "de": f"Tagesbriefing für {scope_label_de}. Derzeit liegen null archivierte Briefe und null offene Fristen vor. Alles ist erledigt.",
            "tr": f"{scope_label_tr} için özet: Şu anda arşivlenmiş mektup ve açık son tarih görevi bulunmuyor.",
            "az": f"{scope_label_az} üzrə xülasə: Hazırda arxivlənmiş məktub və açıq son tarix tapşırığı yoxdur.",
        }
    else:
        dept_en = ", ".join(f"{cnt} in {d.upper()}" for d, cnt in sorted_depts)
        dept_de = ", ".join(f"{cnt} in {d.upper()}" for d, cnt in sorted_depts)
        dept_tr = ", ".join(f"{d.upper()} şubesinde {cnt}" for d, cnt in sorted_depts)
        dept_az = ", ".join(f"{d.upper()} şöbəsində {cnt}" for d, cnt in sorted_depts)

        due_en = f" Your earliest open deadline is {earliest_due} in {earliest_dept}." if earliest_due else " No immediate open deadlines are pending."
        due_de = f" Die nächste offene Frist ist am {earliest_due} in {earliest_dept}." if earliest_due else " Es stehen keine unmittelbaren Fristen an."
        due_tr = f" En yakın son tarih {earliest_due} ({earliest_dept})." if earliest_due else " Bekleyen acil son tarih yok."
        due_az = f" Ən yaxın son tarix {earliest_due} ({earliest_dept})." if earliest_due else " Gözləyən təcili son tarix yoxdur."

        sla_en = f" Alert: {len(urgent_48h_tasks)} open tasks are overdue or due within 48 hours." if urgent_48h_tasks else f" You have {len(open_tasks)} open deadline tasks under normal schedule."
        sla_de = f" Achtung: {len(urgent_48h_tasks)} offene Aufgaben sind überfällig oder innerhalb von 48 Stunden fällig." if urgent_48h_tasks else f" Es gibt {len(open_tasks)} offene Fristaufgaben im normalen Zeitplan."
        sla_tr = f" Uyarı: {len(urgent_48h_tasks)} görev gecikmiş veya 48 saat içinde doluyor." if urgent_48h_tasks else f" Toplam {len(open_tasks)} açık tapşırıq normal takvimde."
        sla_az = f" Diqqət: {len(urgent_48h_tasks)} tapşırıq gecikib və ya 48 saat ərzində bitir." if urgent_48h_tasks else f" Cəmi {len(open_tasks)} açıq son tarix tapşırığı var."

        eur_en = f" Tracked payment obligations total {eur_total:,.2f} Euros." if eur_total > 0 else ""
        eur_de = f" Die erfassten Zahlungsverpflichtungen betragen insgesamt {eur_total:,.2f} Euro." if eur_total > 0 else ""
        eur_tr = f" Toplam mali yükümlülük {eur_total:,.2f} Euro." if eur_total > 0 else ""
        eur_az = f" Ümumi maliyyə öhdəliyi {eur_total:,.2f} avrodur." if eur_total > 0 else ""

        scripts = {
            "en": (
                f"Executive briefing for {scope_label_en}. "
                f"{total_docs} letters have been triaged locally: {crit_cnt} critical, {high_cnt} high priority, and {norm_cnt} normal. "
                f"Department routing: {dept_en}.{eur_en}{due_en}{sla_en} "
                f"Recommended action: review {top_dept_name} first."
            ),
            "de": (
                f"Tagesbriefing für {scope_label_de}. "
                f"{total_docs} Briefe wurden lokal verarbeitet: {crit_cnt} kritisch, {high_cnt} hohe Priorität und {norm_cnt} normal. "
                f"Verteilung nach Abteilungen: {dept_de}.{eur_de}{due_de}{sla_de} "
                f"Empfehlung: Beginnen Sie zuerst mit {top_dept_name}."
            ),
            "tr": (
                f"{scope_label_tr} için günlük özet: Toplam {total_docs} mektup analiz edildi — "
                f"{crit_cnt} kritik, {high_cnt} yüksek öncelikli ve {norm_cnt} normal. "
                f"Şube dağılımı: {dept_tr}.{eur_tr}{due_tr}{sla_tr} "
                f"Önerilen ilk adım: Önce {top_dept_name} kuyruğunu kontrol edin."
            ),
            "az": (
                f"{scope_label_az} üzrə icraçı xülasə: Cəmi {total_docs} məktub analiz olunub — "
                f"{crit_cnt} kritik, {high_cnt} yüksək prioritetli və {norm_cnt} normal. "
                f"Şöbələr üzrə bölgü: {dept_az}.{eur_az}{due_az}{sla_az} "
                f"Tövsiyə olunan ilk addım: Əvvəlcə {top_dept_name} bölməsini yoxlayın."
            ),
        }

    clean_lang = (lang or "en").strip().lower()
    if clean_lang not in scripts:
        clean_lang = "en"
    return {
        "scope_used": used_scope,
        "transcript": scripts[clean_lang],
        "scripts": scripts,
        "stats": {
            "total_docs": total_docs,
            "critical": crit_cnt,
            "high": high_cnt,
            "normal": norm_cnt,
            "by_department": [{"department": d, "docs": c} for d, c in sorted_depts],
            "eur_exposure": eur_total,
            "open_tasks": len(open_tasks),
            "overdue_tasks": len(overdue_tasks),
            "urgent_48h_tasks": len(urgent_48h_tasks),
            "earliest_due": earliest_due,
            "earliest_dept": earliest_dept,
            "top_dept": top_dept_name,
        },
    }

@app.post("/api/briefing/audio")
async def generate_executive_audio_briefing(
    scope: str = Form("all"),
    lang: str = Form("en"),
    voice_lang: str = Form(""),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    _enforce_rate_limit(f"brief:{user['id']}", 10, 60, "Too many briefing requests. Please wait a minute.")
    clean_scope = scope.strip().lower()
    if clean_scope not in ("all", "today"):
        raise HTTPException(400, "Invalid briefing scope")
    clean_lang = lang.strip().lower()
    if clean_lang not in LANG_MAP:
        clean_lang = "en"
    t0 = time.perf_counter()
    brief = _build_executive_briefing(user, scope=clean_scope, lang=clean_lang)
    # Gradium flagship voices natively speak EN & DE (plus FR/ES/PT); display transcript in any UI lang (AZ/TR/DE/EN)
    speak_lang = (voice_lang or ("de" if clean_lang == "de" else "en")).strip().lower()
    if speak_lang not in ("en", "de"):
        speak_lang = "en"
    spoken_text = brief["scripts"][speak_lang]

    audio_b64: Optional[str] = None
    engine_label = "Browser Local Speech Fallback (Set GRADIUM_API_KEY in .env for Gradium Neural Voice)"
    gradium_error: Optional[str] = None

    if _gradium_configured() and gradium is not None:
        api_key = os.environ.get("GRADIUM_API_KEY", "").strip()
        base_url = _validate_gradium_url(os.environ.get("GRADIUM_BASE_URL", "https://eu.api.gradium.ai/api/"))
        default_female_voices = {
            "en": ("dEcrv3B8XGHoox2_", "Rachel"),
            "de": ("POGjiVFGry6yTV2R", "Valerie"),
        }
        def_vid, def_vname = default_female_voices.get(speak_lang, ("dEcrv3B8XGHoox2_", "Rachel"))
        voice_id = (
            os.environ.get(f"GRADIUM_VOICE_ID_{speak_lang.upper()}", "").strip()
            or os.environ.get("GRADIUM_VOICE_ID", "").strip()
            or def_vid
        )
        setup: Dict[str, Any] = {"model_name": "default", "output_format": "wav", "voice_id": voice_id}
        try:
            client = gradium.GradiumClient(base_url=base_url, api_key=api_key)
            res = await client.tts(setup=setup, text=spoken_text)
            if res and getattr(res, "raw_data", None):
                audio_b64 = base64.b64encode(res.raw_data).decode("ascii")
                engine_label = f"Gradium Voice AI (EU • {def_vname} {speak_lang.upper()})"
        except Exception:
            gradium_error = "Gradium Voice API temporarily unreachable"
            engine_label = "Browser Local Speech Fallback (Gradium offline/unreachable)"

    latency_ms = int((time.perf_counter() - t0) * 1000)
    record_audit(
        "gradium_audio_briefing",
        user["username"],
        user["role"],
        _effective_dept(user, None) or "all",
        f"scope={brief['scope_used']} docs={brief['stats']['total_docs']} crit={brief['stats']['critical']} engine={'Gradium' if audio_b64 else 'fallback'} ({latency_ms}ms)",
    )
    return {
        "audio_b64": audio_b64,
        "mime_type": "audio/wav" if audio_b64 else None,
        "engine": engine_label,
        "gradium_used": bool(audio_b64),
        "gradium_error": gradium_error,
        "latency_ms": latency_ms,
        "zero_pii": True,
        "voice_lang": speak_lang,
        "transcript": brief["transcript"],
        "spoken_text": spoken_text,
        "stats": brief["stats"],
    }

@app.post("/api/alerts/critical-sms")
def send_zero_pii_critical_alert(
    phone: str = Form(""),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    if not _has_all_dept_access(user):
        raise HTTPException(403, "Only Admin or Mailroom accounts can dispatch escalation alerts")
    _enforce_rate_limit(f"sms_alert:{user['id']}", 5, 300, "SMS alert rate limit reached. Try again later.")
    conn = get_db()
    u_row = conn.execute("SELECT phone FROM users WHERE id=?", (user["id"],)).fetchone()
    crit_docs = conn.execute("SELECT COUNT(*) FROM documents WHERE LOWER(urgency)='critical'").fetchone()[0]
    open_tasks = conn.execute("SELECT COUNT(*) FROM tasks WHERE status!='done'").fetchone()[0]
    conn.close()
    saved_phone = _dec_str(u_row["phone"]) if u_row and u_row["phone"] else ""
    target = _normalize_phone(phone) or _normalize_phone(saved_phone or os.environ.get("VONAGE_ALERT_TO", ""))
    if len(target) < 8 or len(target) > 15:
        raise HTTPException(400, "Enter a valid international phone number (e.g. +491701234567)")
    # Strictly Zero-PII alert text: zero sender names, zero IBANs, zero tax IDs, zero letter content!
    msg = f"FristGuard Alert (Zero-PII): {crit_docs} CRITICAL doc(s) and {open_tasks} open deadline task(s) in Nordstern Vault. Sign in locally to review."
    res = _vonage_send_zero_pii_sms(target, msg)
    record_audit("vonage_zero_pii_alert", user["username"], user["role"], "all", f"Zero-PII SMS to {_mask_phone(target)} (crit={crit_docs}, open={open_tasks})")
    return {"sent": True, "to_masked": _mask_phone(target), "message_preview": msg, **res}

@app.post("/api/admin/clear-vault")
def admin_clear_vault(admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    _enforce_rate_limit(f"admin:{admin['id']}", 10, 60)
    with _DB_WRITE_LOCK:
        conn = get_db()
        d_cnt = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        t_cnt = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        conn.execute("DELETE FROM tasks")
        conn.execute("DELETE FROM documents")
        conn.commit()
        conn.close()
    f_cnt = 0
    if UPLOAD_DIR.exists():
        for f in UPLOAD_DIR.iterdir():
            if f.is_file() and f.name != ".gitkeep":
                f.unlink()
                f_cnt += 1
    record_audit("admin_clear_vault", admin["username"], admin["role"], "all", f"Cleared {d_cnt} docs, {t_cnt} tasks")
    return {"cleared_documents": d_cnt, "cleared_tasks": t_cnt, "cleared_files": f_cnt}

@app.delete("/api/admin/documents/{doc_id}")
def admin_delete_document(doc_id: str, admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    _enforce_rate_limit(f"admin:{admin['id']}", 30, 60)
    clean_id = (doc_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", clean_id):
        raise HTTPException(400, "Invalid document ID")
    with _DB_WRITE_LOCK:
        conn = get_db()
        row = conn.execute(
            "SELECT id, filename, department, doc_type, sender, reference_id, amount_due, urgency FROM documents WHERE id=?",
            (clean_id,),
        ).fetchone()
        if not row:
            conn.close()
            raise HTTPException(404, "Document not found")
        linked_tasks = conn.execute("SELECT COUNT(*) FROM tasks WHERE doc_id=?", (clean_id,)).fetchone()[0]
        conn.execute("DELETE FROM tasks WHERE doc_id=?", (clean_id,))
        conn.execute("DELETE FROM documents WHERE id=?", (clean_id,))
        conn.commit()
        conn.close()

    file_deleted = False
    fname = (row["filename"] or "").strip()
    if fname and re.fullmatch(r"[A-Za-z0-9._-]{1,180}", fname):
        try:
            target = (UPLOAD_DIR / fname).resolve()
            if target.parent == UPLOAD_DIR.resolve() and target.is_file():
                target.unlink()
                file_deleted = True
        except OSError:
            pass

    dept = (row["department"] or "operations").lower()
    ref_plain = (_dec_str(row["reference_id"]) or "-").strip()
    sender_plain = (_dec_str(row["sender"]) or "-").strip()
    record_audit(
        "admin_delete_document",
        admin["username"],
        admin["role"],
        dept,
        f"Deleted doc={clean_id} ref={ref_plain[:32]} sender={sender_plain[:36]} tasks={linked_tasks} file={int(file_deleted)}",
    )
    return {
        "deleted": True,
        "doc_id": clean_id,
        "deleted_tasks": linked_tasks,
        "file_deleted": file_deleted,
        "audit_logged": True,
    }

@app.delete("/api/admin/tasks/{task_id}")
def admin_delete_task(task_id: str, admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    _enforce_rate_limit(f"admin:{admin['id']}", 30, 60)
    clean_id = (task_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", clean_id):
        raise HTTPException(400, "Invalid task ID")
    with _DB_WRITE_LOCK:
        conn = get_db()
        row = conn.execute(
            "SELECT id, doc_id, owner, due_date, status, task_text, reference_id FROM tasks WHERE id=?",
            (clean_id,),
        ).fetchone()
        if not row:
            conn.close()
            raise HTTPException(404, "Task not found")
        conn.execute("DELETE FROM tasks WHERE id=?", (clean_id,))
        conn.commit()
        conn.close()

    owner = (row["owner"] or "operations").lower()
    ref_plain = (_dec_str(row["reference_id"]) or "-").strip()
    task_plain = (_dec_str(row["task_text"]) or "").strip()
    record_audit(
        "admin_delete_task",
        admin["username"],
        admin["role"],
        owner,
        f"Deleted task={clean_id} doc={row['doc_id'] or '-'} due={row['due_date'] or '-'} ref={ref_plain[:24]} ({task_plain[:48]})",
    )
    return {
        "deleted": True,
        "task_id": clean_id,
        "doc_id": row["doc_id"],
        "audit_logged": True,
    }

@app.get("/api/admin/analytics")
def admin_clickhouse_analytics(admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    _enforce_rate_limit(f"admin_olap:{admin['id']}", 30, 60)
    if chdb is None:
        raise HTTPException(503, "ClickHouse chDB engine is not installed")
    t0 = time.perf_counter()

    dept_sql = (
        "SELECT lower(ifNull(department, 'operations')) AS department, "
        "count() AS docs, "
        "countIf(lower(ifNull(urgency, '')) = 'critical') AS critical_cnt, "
        "countIf(lower(ifNull(urgency, '')) = 'high') AS high_cnt, "
        "countIf(lower(ifNull(urgency, '')) = 'normal') AS normal_cnt, "
        "round(avg(ifNull(slm_latency_ms, 0))) AS avg_ms, "
        "round(quantile(0.95)(ifNull(slm_latency_ms, 0))) AS p95_ms, "
        "round(sum(toFloat64OrZero(extract(ifNull(amount_due, ''), '([0-9]+(?:\\.[0-9]+)?)'))), 2) AS eur_exposure "
        f"FROM sqlite('{_CH_DB_SQL}', 'documents') "
        "GROUP BY department ORDER BY docs DESC"
    )
    tasks_sql = (
        "SELECT lower(ifNull(owner, 'operations')) AS department, "
        "countIf(status != 'done') AS open_tasks, "
        "countIf(status = 'done') AS done_tasks "
        f"FROM sqlite('{_CH_DB_SQL}', 'tasks') "
        "GROUP BY department"
    )
    dtype_sql = (
        "SELECT lower(ifNull(doc_type, 'other')) AS doc_type, count() AS cnt "
        f"FROM sqlite('{_CH_DB_SQL}', 'documents') "
        "GROUP BY doc_type ORDER BY cnt DESC"
    )
    overall_sql = (
        "SELECT count() AS total_docs, "
        "countIf(lower(ifNull(urgency, '')) = 'critical') AS critical_docs, "
        "round(avg(ifNull(slm_latency_ms, 0))) AS avg_ms, "
        "round(quantile(0.95)(ifNull(slm_latency_ms, 0))) AS p95_ms, "
        "round(sum(toFloat64OrZero(extract(ifNull(amount_due, ''), '([0-9]+(?:\\.[0-9]+)?)'))), 2) AS eur_exposure "
        f"FROM sqlite('{_CH_DB_SQL}', 'documents')"
    )

    by_dept = _ch_json_rows(dept_sql)
    tasks_rows = _ch_json_rows(tasks_sql)
    by_doc_type = _ch_json_rows(dtype_sql)
    overall_rows = _ch_json_rows(overall_sql)

    task_map = {r["department"]: r for r in tasks_rows}
    for row in by_dept:
        tr = task_map.get(row["department"], {})
        row["open_tasks"] = int(tr.get("open_tasks") or 0)
        row["done_tasks"] = int(tr.get("done_tasks") or 0)

    audit_summary: List[Dict[str, Any]] = []
    recent_audit: List[Dict[str, Any]] = []
    total_audit = 0
    if AUDIT_LOG_PATH.exists() and AUDIT_LOG_PATH.stat().st_size > 0:
        audit_summary = _ch_json_rows(
            "SELECT event, count() AS cnt, uniqExact(actor) AS unique_actors "
            f"FROM file('{_CH_AUDIT_SQL}', 'JSONEachRow') "
            "GROUP BY event ORDER BY cnt DESC"
        )
        recent_audit = _ch_json_rows(
            "SELECT ts, event, actor, role, department, detail "
            f"FROM file('{_CH_AUDIT_SQL}', 'JSONEachRow') "
            "ORDER BY ts DESC LIMIT 15"
        )
        total_audit = sum(int(x.get("cnt") or 0) for x in audit_summary)

    ov = overall_rows[0] if overall_rows else {}
    total_open_tasks = sum(int(r.get("open_tasks") or 0) for r in tasks_rows)
    query_ms = int((time.perf_counter() - t0) * 1000)

    return {
        "engine": f"ClickHouse {_CH_ENGINE_VER} (chDB {_CHDB_VER})",
        "mode": "100% Offline Embedded OLAP",
        "query_ms": query_ms,
        "totals": {
            "total_docs": int(ov.get("total_docs") or 0),
            "critical_docs": int(ov.get("critical_docs") or 0),
            "open_tasks": total_open_tasks,
            "avg_ms": int(ov.get("avg_ms") or 0),
            "p95_ms": int(ov.get("p95_ms") or 0),
            "eur_exposure": float(ov.get("eur_exposure") or 0.0),
            "audit_events": total_audit,
        },
        "by_department": by_dept,
        "by_doc_type": by_doc_type,
        "audit_summary": audit_summary,
        "recent_audit": recent_audit,
        "sample_sql": (
            "SELECT department, count() AS docs, countIf(urgency='critical') AS critical_cnt, "
            "round(avg(slm_latency_ms)) AS avg_ms, round(quantile(0.95)(slm_latency_ms)) AS p95_ms, "
            "round(sum(toFloat64OrZero(extract(amount_due, '([0-9]+(?:\\.[0-9]+)?)'))), 2) AS eur_exposure "
            "FROM sqlite('mailroom.db', 'documents') GROUP BY department ORDER BY docs DESC"
        ),
    }

_MIME_BY_EXT = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}

@app.get("/api/uploads/{fname}")
def get_upload(fname: str, user: Dict[str, Any] = Depends(get_current_user)):
    _enforce_rate_limit(f"upload_read:{user['id']}", 120, 60)
    if not fname or "/" in fname or "\\" in fname or ".." in fname or len(fname) > 120:
        raise HTTPException(status_code=400, detail="Invalid filename")
    safe_name = Path(fname).name
    conn = get_db()
    row = conn.execute(
        "SELECT filename, department, created_by FROM documents WHERE filename=?",
        (safe_name,),
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404)
    if not _has_all_dept_access(user):
        if (row["department"] or "").lower() != user["department"].lower() and (row["created_by"] or "") != user["username"]:
            raise HTTPException(status_code=403, detail="Access restricted to your department")
    upload_root = UPLOAD_DIR.resolve()
    db_fname = Path(row["filename"]).name
    target_path = (upload_root / db_fname).resolve()
    if not target_path.is_relative_to(upload_root) or not target_path.is_file():
        raise HTTPException(status_code=404)
    try:
        plain_bytes = _dec_bytes(target_path.read_bytes())
    except Exception:
        raise HTTPException(status_code=500, detail="Unable to decrypt stored scan")
    ext = target_path.suffix.lower()
    mime = _MIME_BY_EXT.get(ext, "application/octet-stream")
    safe_dl = re.sub(r"[^A-Za-z0-9._-]", "_", db_fname)
    return Response(
        content=plain_bytes,
        media_type=mime,
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'inline; filename="{safe_dl}"',
        },
    )

@app.post("/api/process")
def process_letter(
    file: Optional[UploadFile] = File(None),
    raw_text: Optional[str] = Form(None),
    target_lang: str = Form("tr"),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    _enforce_rate_limit(f"process:{user['id']}", 30, 60, "Upload rate limit reached. Please wait a moment.")
    clean_tlang = (target_lang or "tr").strip().lower()
    if clean_tlang not in LANG_MAP:
        raise HTTPException(status_code=400, detail="Unsupported target language")
    saved_name, ocr_text = "", (raw_text or "").strip()
    if len(ocr_text) > MAX_RAW_TEXT_CHARS:
        raise HTTPException(status_code=413, detail=f"Text input exceeds {MAX_RAW_TEXT_CHARS}-character limit")
    if file is not None and file.filename:
        orig_name = Path(file.filename).name
        ext = Path(orig_name).suffix.lower()
        if ext not in ALLOWED_UPLOAD_EXTS:
            raise HTTPException(status_code=400, detail="Unsupported file format. Allowed: PDF, PNG, JPG, WEBP, HEIC, TIFF")
        chunks: List[bytes] = []
        total_read = 0
        while True:
            buf = file.file.read(65536)
            if not buf:
                break
            total_read += len(buf)
            if total_read > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="Uploaded file exceeds 15 MB limit")
            chunks.append(buf)
        raw_bytes = b"".join(chunks)
        _validate_upload_bytes(raw_bytes, ext)
        clean_orig = re.sub(r"[^A-Za-z0-9._-]", "_", orig_name)[:80]
        saved_name = f"{uuid.uuid4().hex[:8]}_{clean_orig}"
        upload_root = UPLOAD_DIR.resolve()
        dest_path = (upload_root / saved_name).resolve()
        if not dest_path.is_relative_to(upload_root):
            raise HTTPException(status_code=400, detail="Invalid upload filename")
        try:
            ocr_text = ocr_file(raw_bytes, saved_name)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=400, detail="Could not extract readable text from uploaded scan")
        # Encrypt uploaded scan with AES-256-GCM before storing at rest (chmod 600)
        dest_path.write_bytes(_enc_bytes(raw_bytes))
        _chmod_owner_only(dest_path, 0o600)
    if not ocr_text:
        raise HTTPException(status_code=400, detail="Empty text or unreadable image.")

    slm_res = extract_with_slm(ocr_text)
    data = slm_res["data"]
    src = detect_src(ocr_text)
    src_short = "de" if src == "deu_Latn" else ("tr" if src == "tur_Latn" else "en")
    # Store original text only on upload; full-letter translation runs lazily on-demand when requested
    translations = {src_short: ocr_text}

    sum_en = data.get("summary_en") or ""
    sum_tr = {"en": sum_en}
    raw_deadlines = data.get("deadlines") or []
    task_en_list = [dl.get("task", "Follow up") for dl in raw_deadlines]

    # Translate ONLY the single active target_lang (summary + deadline tasks) in one fast NLLB batch
    if clean_tlang in LANG_MAP and clean_tlang != "en":
        to_tr = [sum_en] + task_en_list
        tr_out = translate_batch(to_tr, "eng_Latn", LANG_MAP[clean_tlang])
        sum_tr[clean_tlang] = tr_out[0]
        task_tgt_list = tr_out[1:]
    else:
        task_tgt_list = task_en_list

    doc_id, created_at = uuid.uuid4().hex[:10], datetime.now().strftime("%Y-%m-%d %H:%M")
    emb = compute_embedding(f"{data.get('sender','')} {data.get('reference_id','')} {sum_en} {ocr_text}")

    task_rows = []
    tasks_out = []
    for dl, t_en, t_tgt in zip(raw_deadlines, task_en_list, task_tgt_list):
        tid = uuid.uuid4().hex[:10]
        t_tr = {"en": t_en}
        if clean_tlang in LANG_MAP and clean_tlang != "en":
            t_tr[clean_tlang] = t_tgt
        owner = dl.get("owner") or data.get("route_to_department", "operations")
        due = dl.get("date", "")
        task_rows.append((
            tid, doc_id, due, _enc_str(t_en), _enc_str(json.dumps(t_tr, ensure_ascii=False)), owner,
            _enc_str(data.get("sender", "")), _enc_str(data.get("reference_id")), data.get("amount_due"), _enc_str(data.get("iban")), "open", created_at
        ))
        tasks_out.append({"id": tid, "due_date": due, "task": t_en, "translations": t_tr, "owner": owner, "status": "open", "created_at": created_at})

    with _DB_WRITE_LOCK:
        conn = get_db()
        conn.execute(
            """INSERT INTO documents (
                id, created_at, filename, ocr_text, doc_type, department, urgency, sender,
                reference_id, amount_due, iban, summary_en, translations_json, raw_json,
                embedding_json, slm_latency_ms, model_source, created_by
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                doc_id, created_at, saved_name, _enc_str(ocr_text), data.get("doc_type", "other"),
                data.get("route_to_department", "operations"), data.get("urgency", "normal"),
                _enc_str(data.get("sender", "Unknown")), _enc_str(data.get("reference_id")), data.get("amount_due"),
                _enc_str(data.get("iban")), _enc_str(sum_en), _enc_str(json.dumps({"letter": translations, "summary": sum_tr}, ensure_ascii=False)),
                _enc_str(json.dumps(data, ensure_ascii=False)), json.dumps(emb), slm_res["latency_ms"], slm_res["source"],
                user["username"],
            ),
        )
        for trow in task_rows:
            conn.execute(
                """INSERT INTO tasks (
                    id, doc_id, due_date, task_text, task_translations_json, owner,
                    sender, reference_id, amount_due, iban, status, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                trow,
            )
        conn.commit()
        conn.close()
    record_audit(
        "letter_triaged",
        user["username"],
        user["role"],
        data.get("route_to_department", "operations"),
        f"doc={doc_id} urg={data.get('urgency','normal')} slm={slm_res['latency_ms']}ms",
    )
    return {"id": doc_id, "created_at": created_at, "created_by": user["username"], "filename": saved_name, "ocr_text": ocr_text, "extracted": data,
            "translations": translations, "summary_translations": sum_tr, "tasks": tasks_out,
            "latency_ms": slm_res["latency_ms"], "model_source": slm_res["source"]}

@app.post("/api/translate/{doc_id}/{lang}")
def translate_doc_on_demand(doc_id: str, lang: str, include_letter: int = 0, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    _enforce_rate_limit(f"translate:{user['id']}", 30, 60)
    did = _validate_id(doc_id, "doc_id")
    if lang not in LANG_MAP:
        raise HTTPException(400, "Unsupported language")
    conn = get_db()
    r = conn.execute("SELECT * FROM documents WHERE id=?", (did,)).fetchone()
    if not r:
        conn.close()
        raise HTTPException(404)
    if not _has_all_dept_access(user) and (r["department"] or "").lower() != user["department"].lower() and (r["created_by"] or "") != user["username"]:
        conn.close()
        raise HTTPException(403, "Access restricted to your department")
    t_rows = conn.execute("SELECT * FROM tasks WHERE doc_id=?", (did,)).fetchall()
    conn.close()

    ocr_plain = _dec_str(r["ocr_text"]) or ""
    sum_plain = _dec_str(r["summary_en"]) or ""
    tr = json.loads(_dec_str(r["translations_json"]) or '{"letter":{},"summary":{}}')
    doc_dirty = False
    if include_letter and lang not in tr["letter"]:
        src = detect_src(ocr_plain)
        tr["letter"][lang] = translate_text(ocr_plain, src, LANG_MAP[lang])
        doc_dirty = True

    # Batch summary + any missing task translations in a single NLLB pass
    need_sum = lang not in tr["summary"]
    missing_task_idx = []
    parsed_tasks = []
    for i, t in enumerate(t_rows):
        tt = json.loads(_dec_str(t["task_translations_json"]) or "{}")
        t_plain = _dec_str(t["task_text"]) or ""
        parsed_tasks.append((t, t_plain, tt))
        if lang not in tt:
            missing_task_idx.append(i)

    batch_items: List[str] = []
    if need_sum:
        batch_items.append(sum_plain)
    for i in missing_task_idx:
        batch_items.append(parsed_tasks[i][1])

    task_updates = []
    if batch_items:
        tr_out = translate_batch(batch_items, "eng_Latn", LANG_MAP[lang])
        pos = 0
        if need_sum:
            tr["summary"][lang] = tr_out[0]
            doc_dirty = True
            pos = 1
        for idx in missing_task_idx:
            t, _t_plain, tt = parsed_tasks[idx]
            tt[lang] = tr_out[pos]
            pos += 1
            task_updates.append((_enc_str(json.dumps(tt, ensure_ascii=False)), t["id"]))

    tasks_out = [
        {"id": t["id"], "due_date": t["due_date"], "task": t_plain, "translations": tt, "owner": t["owner"], "status": t["status"], "created_at": t["created_at"] or r["created_at"]}
        for t, t_plain, tt in parsed_tasks
    ]

    if doc_dirty or task_updates:
        with _DB_WRITE_LOCK:
            conn = get_db()
            if doc_dirty:
                conn.execute("UPDATE documents SET translations_json=? WHERE id=?", (_enc_str(json.dumps(tr, ensure_ascii=False)), did))
            for tt_json, tid in task_updates:
                conn.execute("UPDATE tasks SET task_translations_json=? WHERE id=?", (tt_json, tid))
            conn.commit()
            conn.close()
    return {"translations": tr["letter"], "summary_translations": tr["summary"], "tasks": tasks_out}

@app.post("/api/documents/{doc_id}/department")
def update_document_department(doc_id: str, department: str = Form(...), user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if not _has_all_dept_access(user):
        raise HTTPException(403, "Only Admin or Mailroom accounts can re-route archived documents")
    _enforce_rate_limit(f"reroute:{user['id']}", 40, 60)
    did = _validate_id(doc_id, "doc_id")
    clean_dept = department.strip().lower()
    if clean_dept not in ("finance", "legal", "hr", "operations"):
        raise HTTPException(400, "Invalid department")
    with _DB_WRITE_LOCK:
        conn = get_db()
        r = conn.execute("SELECT id FROM documents WHERE id=?", (did,)).fetchone()
        if not r:
            conn.close()
            raise HTTPException(404)
        conn.execute("UPDATE documents SET department=? WHERE id=?", (clean_dept, did))
        cur = conn.execute("UPDATE tasks SET owner=? WHERE doc_id=?", (clean_dept, did))
        conn.commit()
        conn.close()
    record_audit("doc_rerouted", user["username"], user["role"], clean_dept, f"doc={did} -> {clean_dept.upper()} (+{cur.rowcount} tasks)")
    return {"id": did, "department": clean_dept, "updated_tasks": cur.rowcount}

@app.get("/api/documents")
def list_documents(department: Optional[str] = None, user: Dict[str, Any] = Depends(get_current_user)) -> List[Dict[str, Any]]:
    eff = _effective_dept(user, department)
    conn = get_db()
    rows = conn.execute("SELECT * FROM documents WHERE LOWER(department)=LOWER(?) ORDER BY created_at DESC, rowid DESC LIMIT 500", (eff,)).fetchall() if eff else conn.execute("SELECT * FROM documents ORDER BY created_at DESC, rowid DESC LIMIT 500").fetchall()
    t_rows = conn.execute("SELECT * FROM tasks ORDER BY due_date ASC, rowid ASC LIMIT 1000").fetchall()
    conn.close()
    tasks_by_doc: Dict[str, List[Dict[str, Any]]] = {}
    for t in t_rows:
        tasks_by_doc.setdefault(t["doc_id"] or "", []).append({
            "id": t["id"], "due_date": t["due_date"], "task": _dec_str(t["task_text"]) or "",
            "translations": json.loads(_dec_str(t["task_translations_json"]) or "{}"),
            "owner": t["owner"], "status": t["status"], "created_at": t["created_at"] or ""
        })
    out = []
    for r in rows:
        tr = json.loads(_dec_str(r["translations_json"]) or '{"letter":{},"summary":{}}')
        d_tasks = tasks_by_doc.get(r["id"], [])
        first_due = next((x["due_date"] for x in d_tasks if x.get("due_date")), None)
        first_tid = d_tasks[0]["id"] if d_tasks else None
        out.append({
            "id": r["id"], "created_at": r["created_at"], "created_by": r["created_by"], "filename": r["filename"], "ocr_text": _dec_str(r["ocr_text"]) or "",
            "doc_type": r["doc_type"], "sender": _dec_str(r["sender"]) or "", "department": r["department"], "urgency": r["urgency"],
            "reference_id": _dec_str(r["reference_id"]), "amount_due": r["amount_due"], "iban": _dec_str(r["iban"]),
            "summary_en": _dec_str(r["summary_en"]) or "", "summary_translations": tr["summary"],
            "translations": tr["letter"], "latency_ms": r["slm_latency_ms"], "model_source": r["model_source"],
            "due_date": first_due, "first_task_id": first_tid, "tasks": d_tasks
        })
    return out

@app.get("/api/tasks")
def list_tasks(department: Optional[str] = None, user: Dict[str, Any] = Depends(get_current_user)) -> List[Dict[str, Any]]:
    eff = _effective_dept(user, department)
    conn = get_db()
    q = """SELECT t.*, d.created_at AS doc_created_at FROM tasks t
           LEFT JOIN documents d ON t.doc_id = d.id"""
    rows = conn.execute(q + " WHERE LOWER(t.owner)=LOWER(?) ORDER BY CASE WHEN t.due_date IS NULL OR t.due_date='' THEN 1 ELSE 0 END, t.due_date ASC, t.rowid DESC LIMIT 1000", (eff,)).fetchall() if eff else conn.execute(q + " ORDER BY CASE WHEN t.due_date IS NULL OR t.due_date='' THEN 1 ELSE 0 END, t.due_date ASC, t.rowid DESC LIMIT 1000").fetchall()
    conn.close()
    return [{
        "id": r["id"], "doc_id": r["doc_id"], "due_date": r["due_date"], "task": _dec_str(r["task_text"]) or "",
        "translations": json.loads(_dec_str(r["task_translations_json"]) or "{}"),
        "owner": r["owner"], "sender": _dec_str(r["sender"]) or "", "reference_id": _dec_str(r["reference_id"]),
        "amount_due": r["amount_due"], "iban": _dec_str(r["iban"]), "status": r["status"],
        "created_at": r["created_at"] or r["doc_created_at"] or datetime.now().strftime("%Y-%m-%d %H:%M")
    } for r in rows]

@app.post("/api/tasks")
def create_task(
    task_text: str = Form(...),
    due_date: str = Form(""),
    owner: str = Form("finance"),
    doc_id: str = Form(""),
    sender: str = Form("Manual Entry"),
    reference_id: str = Form("MANUAL"),
    amount_due: str = Form(""),
    iban: str = Form(""),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    _enforce_rate_limit(f"tasks:{user['id']}", 40, 60)
    clean_txt = task_text.strip()[:400]
    if not clean_txt:
        raise HTTPException(400, "Empty task description")
    clean_due = due_date.strip()
    if clean_due and not _DATE_RE.match(clean_due):
        raise HTTPException(400, "Due date must follow YYYY-MM-DD format")
    clean_doc_id = _validate_id(doc_id, "doc_id") if doc_id.strip() else None
    clean_sender = sender.strip()[:120] or "Manual Entry"
    clean_ref = reference_id.strip()[:80] or None
    clean_amt = amount_due.strip()[:40] or None
    clean_iban = iban.strip()[:40] or None

    norm_owner = owner.strip().lower() or "operations"
    if not _has_all_dept_access(user):
        norm_owner = user["department"].lower()
    elif norm_owner not in ("finance", "legal", "hr", "operations"):
        raise HTTPException(400, "Invalid department owner")

    if clean_doc_id:
        conn_chk = get_db()
        drow = conn_chk.execute("SELECT department FROM documents WHERE id=?", (clean_doc_id,)).fetchone()
        conn_chk.close()
        if not drow:
            raise HTTPException(404, "Referenced document not found")
        _assert_dept_access(user, drow["department"])

    tid = uuid.uuid4().hex[:10]
    tr_map = {"en": clean_txt, "tr": clean_txt, "de": clean_txt, "az": clean_txt}
    task_created_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    with _DB_WRITE_LOCK:
        conn = get_db()
        conn.execute(
            """INSERT INTO tasks (
                id, doc_id, due_date, task_text, task_translations_json, owner,
                sender, reference_id, amount_due, iban, status, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                tid, clean_doc_id, clean_due, _enc_str(clean_txt), _enc_str(json.dumps(tr_map, ensure_ascii=False)),
                norm_owner, _enc_str(clean_sender), _enc_str(clean_ref), clean_amt, _enc_str(clean_iban), "open", task_created_at
            ),
        )
        conn.commit()
        conn.close()
    return {
        "id": tid, "doc_id": clean_doc_id, "due_date": clean_due, "task": clean_txt,
        "translations": tr_map, "owner": norm_owner, "sender": clean_sender,
        "reference_id": clean_ref, "status": "open", "created_at": task_created_at
    }

@app.post("/api/tasks/{task_id}/toggle")
def toggle_task(task_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, str]:
    _enforce_rate_limit(f"tasks:{user['id']}", 60, 60)
    tid = _validate_id(task_id, "task_id")
    with _DB_WRITE_LOCK:
        conn = get_db()
        r = conn.execute("SELECT status, owner FROM tasks WHERE id=?", (tid,)).fetchone()
        if not r:
            conn.close()
            raise HTTPException(404)
        if not _has_all_dept_access(user) and (r["owner"] or "").lower() != user["department"].lower():
            conn.close()
            raise HTTPException(403, "Access restricted to your department")
        ns = "done" if r["status"] == "open" else "open"
        conn.execute("UPDATE tasks SET status=? WHERE id=?", (ns, tid))
        conn.commit()
        conn.close()
    return {"status": ns}

@app.post("/api/tasks/{task_id}/owner")
def update_task_owner(task_id: str, owner: str = Form(...), user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, str]:
    if not _has_all_dept_access(user):
        raise HTTPException(403, "Only Admin or Mailroom accounts can reassign tasks across departments")
    _enforce_rate_limit(f"tasks:{user['id']}", 40, 60)
    tid = _validate_id(task_id, "task_id")
    clean_owner = owner.strip().lower()
    if clean_owner not in ("finance", "legal", "hr", "operations"):
        raise HTTPException(400, "Invalid department")
    with _DB_WRITE_LOCK:
        conn = get_db()
        r = conn.execute("SELECT id, owner FROM tasks WHERE id=?", (tid,)).fetchone()
        if not r:
            conn.close()
            raise HTTPException(404)
        conn.execute("UPDATE tasks SET owner=? WHERE id=?", (clean_owner, tid))
        conn.commit()
        conn.close()
    return {"owner": clean_owner}

@app.get("/api/tasks-bundle.ics")
def export_all_open_ics(user: Dict[str, Any] = Depends(get_current_user)) -> Response:
    eff = _effective_dept(user, None)
    conn = get_db()
    rows = conn.execute("SELECT * FROM tasks WHERE status!='done' AND LOWER(owner)=LOWER(?) ORDER BY due_date ASC LIMIT 500", (eff,)).fetchall() if eff else conn.execute("SELECT * FROM tasks WHERE status!='done' ORDER BY due_date ASC LIMIT 500").fetchall()
    conn.close()
    events = []
    for r in rows:
        dc = (r["due_date"] or datetime.now().strftime("%Y-%m-%d")).replace("-", "")
        if len(dc) != 8 or not dc.isdigit():
            dc = datetime.now().strftime("%Y%m%d")
        de = (datetime.strptime(dc, "%Y%m%d") + timedelta(days=1)).strftime("%Y%m%d")
        t_txt = _ics_escape(_dec_str(r["task_text"]))
        t_snd = _ics_escape(_dec_str(r["sender"]) or "-")
        t_ref = _ics_escape(_dec_str(r["reference_id"]) or "-")
        t_amt = _ics_escape(r["amount_due"] or "-")
        t_iban = _ics_escape(_dec_str(r["iban"]) or "-")
        t_own = _ics_escape((r["owner"] or "OPS").upper())
        events.append(
            f"BEGIN:VEVENT\r\nUID:{_ics_escape(r['id'])}@fristguard\r\nDTSTART;VALUE=DATE:{dc}\r\nDTEND;VALUE=DATE:{de}\r\n"
            f"SUMMARY:[{t_own}] {t_txt}\r\n"
            f"DESCRIPTION:Sender: {t_snd} | Ref: {t_ref} | Amount: {t_amt} | IBAN: {t_iban}\r\n"
            f"BEGIN:VALARM\r\nTRIGGER:-P3D\r\nACTION:DISPLAY\r\nDESCRIPTION:Deadline\r\nEND:VALARM\r\nEND:VEVENT"
        )
    ics = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//FristGuard AI//Air-Gapped Mailroom//EN\r\n" + ("\r\n".join(events) + "\r\n" if events else "") + "END:VCALENDAR\r\n"
    return Response(content=ics, media_type="text/calendar", headers={"Content-Disposition": 'attachment; filename="fristguard_open_tasks.ics"', "Cache-Control": "no-store"})

@app.get("/api/tasks/{task_id}/ics")
def export_ics(task_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Response:
    tid = _validate_id(task_id, "task_id")
    conn = get_db()
    r = conn.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    conn.close()
    if not r:
        raise HTTPException(404)
    _assert_dept_access(user, r["owner"])
    dc = (r["due_date"] or datetime.now().strftime("%Y-%m-%d")).replace("-", "")
    if len(dc) != 8 or not dc.isdigit():
        dc = datetime.now().strftime("%Y%m%d")
    de = (datetime.strptime(dc, "%Y%m%d") + timedelta(days=1)).strftime("%Y%m%d")
    t_txt = _ics_escape(_dec_str(r["task_text"]))
    t_snd = _ics_escape(_dec_str(r["sender"]) or "-")
    t_ref = _ics_escape(_dec_str(r["reference_id"]) or "-")
    t_amt = _ics_escape(r["amount_due"] or "-")
    t_iban = _ics_escape(_dec_str(r["iban"]) or "-")
    t_own = _ics_escape((r["owner"] or "OPS").upper())
    ics = f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:{_ics_escape(r['id'])}@fristguard\r\nDTSTART;VALUE=DATE:{dc}\r\nDTEND;VALUE=DATE:{de}\r\nSUMMARY:[{t_own}] {t_txt}\r\nDESCRIPTION:Sender: {t_snd} | Ref: {t_ref} | Amount: {t_amt} | IBAN: {t_iban}\r\nBEGIN:VALARM\r\nTRIGGER:-P3D\r\nACTION:DISPLAY\r\nDESCRIPTION:Deadline\r\nEND:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    return Response(content=ics, media_type="text/calendar", headers={"Content-Disposition": f'attachment; filename="task_{tid}.ics"', "Cache-Control": "no-store"})

_NORM_TRANS = str.maketrans({
    "ü": "u", "ö": "o", "ä": "a", "ş": "s", "ç": "c", "ğ": "g", "ı": "i", "ə": "e",
    "Ü": "u", "Ö": "o", "Ä": "a", "Ş": "s", "Ç": "c", "Ğ": "g", "İ": "i", "Ə": "e",
})

SEARCH_INTENTS = {
    "tax_id": {
        "triggers": ["steuer", "steur", "steuernummer", "steuerid", "stnr", "ustid", "ustidnr", "finanzamt", "vergi", "voen", "tax", "taxid", "umsatzsteuer", "mwst", "kdv", "edv"],
        "expand": ["steuernummer", "stnr", "steuer-id", "ust-idnr", "finanzamt", "umsatzsteuer", "tax", "vergi"],
        "doc_types": {"tax"},
    },
    "iban": {
        "triggers": ["iban", "konto", "bank", "hesab", "hesap", "sepa", "bic", "swift", "transfer", "uberweisung", "kocurme", "odeme", "payment", "zahl"],
        "expand": ["iban", "konto", "sepa", "bank", "transfer", "zahlbar", "uberweisen", "odeme"],
        "doc_types": {"bank", "invoice_mahnung", "tax"},
    },
    "amount": {
        "triggers": ["amount", "betrag", "mebleg", "borc", "tutar", "eur", "euro", "fatura", "rechnung", "invoice", "fee", "price", "qiymet", "summe", "offene"],
        "expand": ["eur", "betrag", "rechnung", "fatura", "invoice", "amount", "tutar"],
        "doc_types": {"invoice_mahnung", "tax", "utility", "insurance"},
    },
    "deadline": {
        "triggers": ["deadline", "frist", "tarix", "tarih", "son", "due", "vade", "termin", "spatestens", "within", "gun", "tage", "days", "odeme"],
        "expand": ["frist", "spatestens", "deadline", "due", "zahlungsfrist", "icinde"],
        "doc_types": set(),
    },
    "sender": {
        "triggers": ["sender", "gonderen", "sirket", "firma", "company", "absender", "vendor", "supplier", "kimden", "kim", "from"],
        "expand": [],
        "doc_types": set(),
    },
    "legal": {
        "triggers": ["mahnung", "mahung", "legal", "huquq", "hukuk", "ihtar", "klage", "gericht", "anwalt", "kanzlei", "kundigung", "contract", "muqavile", "sozlesme", "termination", "dsgvo", "gdpr"],
        "expand": ["mahnung", "kanzlei", "legal", "kundigung", "contract", "gericht"],
        "doc_types": {"invoice_mahnung", "contract_notice", "authority_notice"},
    },
    "customs": {
        "triggers": ["customs", "zoll", "gumruk", "gomruk", "eori", "beyanname", "sevkiyat", "shipment", "container", "dhl", "import", "ithalat", "idxal"],
        "expand": ["zoll", "gumruk", "customs", "eori", "beyanname", "sevkiyat", "einfuhr"],
        "doc_types": {"customs_logistics"},
    },
    "hr": {
        "triggers": ["hr", "kadr", "permit", "viza", "visa", "auslanderbehorde", "aok", "krankenkasse", "rentenversicherung", "maas", "salary", "personal"],
        "expand": ["auslanderbehorde", "aok", "rentenversicherung", "permit", "hr"],
        "doc_types": {"hr_permit"},
    },
}

_STOP_WORDS = {"ve", "və", "and", "the", "for", "bir", "bu", "ne", "nə", "nedir", "nədir", "menim", "mənim", "oz", "öz", "my", "our", "is", "are", "was", "der", "die", "das", "und", "von", "mit", "fur", "ich", "wir", "ile", "ucun", "üçün", "de", "da", "in", "on", "of", "to", "id", "no", "nr"}

def _norm_text(s: str) -> str:
    return (s or "").replace("ß", "ss").translate(_NORM_TRANS).lower()

def _norm_words(s: str) -> List[str]:
    return [w for w in re.split(r"[^a-z0-9]+", _norm_text(s)) if len(w) >= 2]

def _fuzzy_word_match(qtok: str, words: List[str]) -> float:
    if not qtok or not words:
        return 0.0
    best = 0.0
    qlen = len(qtok)
    for w in words:
        if qtok == w:
            return 1.0
        if qlen >= 3 and (qtok in w or (len(w) >= 4 and w in qtok)):
            if 0.94 > best:
                best = 0.94
            continue
        if qlen >= 4 and len(w) >= 4:
            # Direct fuzzy match or prefix fuzzy match (e.g. "steur" vs "steuernummer"[:6]="steuer")
            r1 = SequenceMatcher(None, qtok, w).ratio()
            pref = w[: min(len(w), qlen + 1)]
            r2 = SequenceMatcher(None, qtok, pref).ratio() if len(w) > qlen else 0.0
            r = max(r1, r2)
            if r >= 0.78 and r > best:
                best = r
    return best

def _detect_intents(q_words: List[str], q_norm: str) -> set:
    found = set()
    joined = q_norm.replace(" ", "").replace("-", "")
    for intent, cfg in SEARCH_INTENTS.items():
        trigs = cfg["triggers"]
        for t in trigs:
            if len(t) >= 4 and t in joined:
                found.add(intent)
                break
        if intent in found:
            continue
        for qw in q_words:
            if _fuzzy_word_match(qw, trigs) >= 0.80:
                found.add(intent)
                break
    return found

_TAX_ID_RE = re.compile(
    r"(?i:Steuernummer|StNr\.?|Steuer-?ID|Identifikationsnummer|USt-?IdNr\.?|Tax[ \t]*ID|Vergi[ \t]*(?:No|Numaras[ıi])|VÖEN)[ \t]*[:#\-]?[ \t]*([A-Z]{0,2}[ \t]*[0-9][0-9/\-]{3,20}(?:[ \t]+[0-9]{2,5}){0,3})"
)

def _extract_tax_id(ocr_text: str, doc_type: str, ref_id: Optional[str]) -> Optional[str]:
    m = _TAX_ID_RE.search(ocr_text or "")
    if m:
        val = re.sub(r"\s+", " ", m.group(1)).strip(" .,;:|")
        if len(val) >= 5:
            return val
    if (doc_type or "").lower() == "tax" and ref_id:
        return ref_id
    return None

def _build_extracted_facts(top_docs: List[Dict[str, Any]], intents: set) -> List[Dict[str, str]]:
    facts: List[Dict[str, str]] = []
    seen = set()
    def add_fact(label: str, value: Optional[str], doc: Dict[str, Any]):
        if not value:
            return
        key = (label, value)
        if key in seen:
            return
        seen.add(key)
        facts.append({"label": label, "value": str(value), "sender": doc.get("sender") or "-", "doc_id": doc.get("id") or ""})

    for doc in top_docs[:3]:
        if "tax_id" in intents or doc.get("tax_id"):
            if doc.get("tax_id"):
                add_fact("Steuernummer / Tax ID", doc["tax_id"], doc)
        if "iban" in intents and doc.get("iban"):
            add_fact("IBAN", doc["iban"], doc)
        if "amount" in intents and doc.get("amount_due"):
            add_fact("Amount Due", doc["amount_due"], doc)
        if "deadline" in intents and doc.get("due_date"):
            add_fact("Deadline", doc["due_date"], doc)
        if "sender" in intents and doc.get("sender"):
            add_fact("Sender / Organization", doc["sender"], doc)
    # If no specific intent pinned a fact, surface key identifiers from #1 match
    if not facts and top_docs:
        d0 = top_docs[0]
        if d0.get("tax_id"):
            add_fact("Steuernummer / Tax ID", d0["tax_id"], d0)
        elif d0.get("reference_id"):
            add_fact("Reference ID", d0["reference_id"], d0)
        if d0.get("amount_due"):
            add_fact("Amount Due", d0["amount_due"], d0)
        if d0.get("due_date"):
            add_fact("Deadline", d0["due_date"], d0)
        if d0.get("iban"):
            add_fact("IBAN", d0["iban"], d0)
    return facts[:5]

def _translate_short_answer(text_en: str, lang: str) -> str:
    tgt = (lang or "en").strip().lower()
    if not text_en or tgt == "en" or tgt not in LANG_MAP:
        return text_en
    try:
        return translate_batch([text_en], "eng_Latn", LANG_MAP[tgt])[0]
    except Exception:
        return text_en

def _synthesize_rag_answer(qc: str, top_docs: List[Dict[str, Any]], facts: List[Dict[str, str]], intents: set, lang: str) -> Dict[str, str]:
    if not top_docs:
        return {"answer": "", "source": "none"}

    # 1. Fact-focused queries (Tax ID, IBAN, Amount, Deadline): exact hallucination-proof native 4-language templates
    #    so exact Steuernummer/IBAN/Amount/Date digits are NEVER altered by neural translation.
    fact_intents = intents & {"tax_id", "iban", "amount", "deadline"}
    if fact_intents and facts:
        tgt = (lang or "en").strip().lower()
        prefixes = {
            "az": "Şəxsi arxivinizdə tapılan dəqiq məlumatlar:",
            "tr": "Özel arşivinizde bulunan kesin bilgiler:",
            "de": "Exakte Treffer in Ihrem privaten Archiv:",
            "en": "Verified records found in your private vault:",
        }
        due_lbl = {"az": "Son tarix", "tr": "Son tarih", "de": "Frist", "en": "Deadline"}.get(tgt, "Deadline")
        amt_lbl = {"az": "Məbləğ", "tr": "Tutar", "de": "Betrag", "en": "Amount"}.get(tgt, "Amount")
        fact_bits = [f"{f['label']}: {f['value']} ({f['sender']})" for f in facts[:3]]
        d0 = top_docs[0]
        extra = []
        if d0.get("amount_due") and "amount" not in fact_intents:
            extra.append(f"{amt_lbl}: {d0['amount_due']}")
        if d0.get("due_date") and "deadline" not in fact_intents:
            extra.append(f"{due_lbl}: {d0['due_date']}")
        ans = f"{prefixes.get(tgt, prefixes['en'])} " + "; ".join(fact_bits) + "."
        if extra:
            ans += f" ({d0.get('sender')} — " + ", ".join(extra) + ")"
        return {
            "answer": ans,
            "source": "Verified Exact Vault Match",
        }

    # 2. General / company / topic queries: focused local SLM RAG in English, then guaranteed translation to `lang`
    best_score = top_docs[0].get("score", 0.0)
    rel_docs = [d for i, d in enumerate(top_docs[:3]) if i == 0 or d.get("score", 0.0) >= best_score * 0.62]

    ctx_lines = []
    for i, d in enumerate(rel_docs, 1):
        snippet = re.sub(r"\s+", " ", d.get("ocr_text") or "")[:450]
        ctx_lines.append(
            f"[Doc {i}] Sender: {d.get('sender') or '-'} | Type: {d.get('doc_type') or '-'} | Dept: {d.get('department') or '-'} | "
            f"TaxID: {d.get('tax_id') or '-'} | Ref: {d.get('reference_id') or '-'} | Amount: {d.get('amount_due') or '-'} | "
            f"IBAN: {d.get('iban') or '-'} | Deadline: {d.get('due_date') or '-'} | Text: {snippet}"
        )
    facts_line = "; ".join(f"{f['label']}={f['value']} ({f['sender']})" for f in facts[:3]) if facts else "none"
    sys_prompt = (
        "You are an offline private mailroom assistant answering strictly from the provided company letters. "
        "Directly answer what the user asked in 1-2 short factual English sentences. "
        "Always include the exact sender name, reference ID, Tax ID, IBAN, amount, or deadline from the records. "
        "Never mention unrelated letters and never invent information."
    )
    user_prompt = f"User Question: {qc}\nPinned Facts: {facts_line}\n\nRelevant Vault Records:\n" + "\n".join(ctx_lines)
    try:
        with _SLM_SEM:
            with httpx.Client(timeout=20.0) as client:
                r = client.post(
                    LLAMA_URL,
                    json={
                        "model": "local-slm",
                        "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
                        "temperature": 0.1,
                        "max_tokens": 180,
                    },
                )
                r.raise_for_status()
                ans_en = r.json()["choices"][0]["message"]["content"].strip()
                ans_en = re.sub(r"<think>.*?</think>", "", ans_en, flags=re.DOTALL).strip()
                if ans_en:
                    return {
                        "answer": _translate_short_answer(ans_en, lang),
                        "source": "Local SLM RAG (:8080)",
                    }
    except Exception:
        pass

    # Deterministic fallback summary if :8080 is busy/off
    parts = []
    if facts:
        parts.append(" | ".join(f"{f['label']}: {f['value']} ({f['sender']})" for f in facts[:3]))
    else:
        d0 = top_docs[0]
        parts.append(f"{d0.get('sender')}: {d0.get('summary_en') or ''}")
    return {"answer": _translate_short_answer(" ".join(parts).strip(), lang), "source": "Local Structured Match"}

@app.get("/api/search")
def semantic_search(q: str, lang: str = "tr", include_answer: int = 0, user: Dict[str, Any] = Depends(get_current_user)) -> Any:
    _enforce_rate_limit(f"search:{user['id']}", 60, 60)
    qc = q.strip()
    if len(qc) > MAX_SEARCH_QUERY_CHARS:
        raise HTTPException(status_code=400, detail=f"Search query exceeds {MAX_SEARCH_QUERY_CHARS}-character limit")
    clean_lang = (lang or "tr").strip().lower()
    if clean_lang not in LANG_MAP:
        clean_lang = "en"
    if not qc:
        return {"query": "", "results": [], "answer": "", "answer_source": "none", "extracted_facts": [], "intents": []} if include_answer else []

    q_norm = _norm_text(qc)
    q_words_all = _norm_words(qc)
    q_words = [w for w in q_words_all if w not in _STOP_WORDS] or q_words_all
    intents = _detect_intents(q_words_all, q_norm)

    # Expand query for stronger embedding + lexical recall on B2B abbreviations & typos
    exp_terms: List[str] = []
    for intent in intents:
        exp_terms.extend(SEARCH_INTENTS[intent]["expand"])
    embed_query = qc + (" " + " ".join(exp_terms[:8]) if exp_terms else "")
    qe = compute_embedding(embed_query)

    eff = _effective_dept(user, None)
    conn = get_db()
    rows = conn.execute("SELECT * FROM documents WHERE LOWER(department)=LOWER(?) ORDER BY created_at DESC LIMIT 500", (eff,)).fetchall() if eff else conn.execute("SELECT * FROM documents ORDER BY created_at DESC LIMIT 500").fetchall()
    t_rows = conn.execute("SELECT doc_id, due_date, task_text, owner FROM tasks ORDER BY CASE WHEN due_date IS NULL OR due_date='' THEN 1 ELSE 0 END, due_date ASC LIMIT 1000").fetchall()
    conn.close()

    due_map: Dict[str, str] = {}
    task_blob_map: Dict[str, List[str]] = {}
    for tr_row in t_rows:
        did = tr_row["doc_id"]
        if not did:
            continue
        if tr_row["due_date"] and did not in due_map:
            due_map[did] = tr_row["due_date"]
        task_blob_map.setdefault(did, []).append(f"{_dec_str(tr_row['task_text']) or ''} {tr_row['due_date'] or ''} {tr_row['owner'] or ''}")

    out = []
    for r in rows:
        emb = json.loads(r["embedding_json"] or "[]")
        sim = sum(x * y for x, y in zip(qe, emb)) if (qe and emb) else 0.0
        ocr_plain = _dec_str(r["ocr_text"]) or ""
        sender_plain = _dec_str(r["sender"]) or ""
        ref_plain = _dec_str(r["reference_id"])
        iban_plain = _dec_str(r["iban"])
        sum_plain = _dec_str(r["summary_en"]) or ""
        tr = json.loads(_dec_str(r["translations_json"]) or '{"letter":{},"summary":{}}')
        tax_id = _extract_tax_id(ocr_plain, r["doc_type"], ref_plain)
        due_date = due_map.get(r["id"])

        sender_words = _norm_words(sender_plain)
        id_words = _norm_words(f"{ref_plain or ''} {iban_plain or ''} {r['amount_due'] or ''} {tax_id or ''}")
        meta_words = _norm_words(f"{r['doc_type'] or ''} {r['department'] or ''} {' '.join(task_blob_map.get(r['id'], []))}")
        body_blob = f"{sum_plain} {ocr_plain} {json.dumps(tr, ensure_ascii=False)}"
        body_words = _norm_words(body_blob)
        all_doc_words = list(dict.fromkeys(sender_words + id_words + meta_words + body_words))

        # Field-weighted fuzzy token matching
        token_scores = []
        sender_hit = False
        id_hit = False
        for qw in q_words:
            s_sc = _fuzzy_word_match(qw, sender_words)
            i_sc = _fuzzy_word_match(qw, id_words)
            m_sc = _fuzzy_word_match(qw, meta_words)
            b_sc = _fuzzy_word_match(qw, body_words)
            if s_sc >= 0.80:
                sender_hit = True
            if i_sc >= 0.80:
                id_hit = True
            token_scores.append(max(s_sc * 1.35, i_sc * 1.25, m_sc * 1.0, b_sc * 0.85))

        lexical = (sum(token_scores) / max(len(q_words), 1)) if q_words else 0.0
        # Synonym expansion hits
        exp_hits = sum(1 for et in set(exp_terms) if _fuzzy_word_match(_norm_text(et), all_doc_words) >= 0.82)
        exp_boost = min(0.35, exp_hits * 0.12)

        # Intent-aware field boosts
        intent_boost = 0.0
        for intent in intents:
            if r["doc_type"] in SEARCH_INTENTS[intent]["doc_types"]:
                intent_boost += 0.22
        if "tax_id" in intents and tax_id:
            intent_boost += 0.42
        if "iban" in intents and iban_plain:
            intent_boost += 0.25
        if "amount" in intents and r["amount_due"]:
            intent_boost += 0.20
        if "deadline" in intents and due_date:
            intent_boost += 0.22
        if "sender" in intents and sender_hit:
            intent_boost += 0.25
        if sender_hit:
            intent_boost += 0.28
        if id_hit:
            intent_boost += 0.25

        tot = round(sim * 0.70 + lexical * 0.65 + exp_boost + intent_boost, 3)
        if tot > 0.22 or lexical >= 0.55 or sender_hit or id_hit or (intents and intent_boost >= 0.40):
            out.append({
                "score": tot, "id": r["id"], "created_at": r["created_at"], "due_date": due_date,
                "doc_type": r["doc_type"], "urgency": r["urgency"], "filename": r["filename"], "ocr_text": ocr_plain,
                "sender": sender_plain, "department": r["department"], "reference_id": ref_plain,
                "tax_id": tax_id, "amount_due": r["amount_due"], "iban": iban_plain, "summary_en": sum_plain,
                "summary_translations": tr["summary"], "translations": tr["letter"]
            })
    out.sort(key=lambda x: x["score"], reverse=True)
    top_results = out[:8]
    if not include_answer:
        return top_results

    facts = _build_extracted_facts(top_results, intents)
    rag = _synthesize_rag_answer(qc, top_results, facts, intents, clean_lang)
    record_audit("vault_search", user["username"], user["role"], eff or "all", f"intents={','.join(sorted(intents)) or 'general'} matches={len(top_results)} lang={clean_lang}")
    return {
        "query": qc,
        "results": top_results,
        "answer": rag["answer"],
        "answer_source": rag["source"],
        "extracted_facts": facts,
        "intents": sorted(intents),
    }

@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (BASE_DIR / "index.html").read_text(encoding="utf-8")
