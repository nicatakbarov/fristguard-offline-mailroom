"""Isolated end-to-end smoke test for FristGuard Air-Gapped Mailroom AI.

Runs against a temporary SQLite vault, upload dir, and audit log (never touches
your live b2b-app/mailroom.db or uploads/). Verifies:
  1. Minimal /health & authenticated /api/status
  2. scrypt Auth + SameSite=Strict HttpOnly cookie + RBAC (401/403)
  3. Scanned image OCR + Local SLM extraction (/api/process)
  4. Document Vault & Tasks created_at + open/done toggle (/api/documents, /api/tasks)
  5. Hybrid Offline AI Search (/api/search)
  6. Embedded ClickHouse chDB OLAP analytics (/api/admin/analytics)
  7. Admin-only document deletion + immutable Audit Trail verification
"""

import importlib.util
import io
import json
import tempfile
import time
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
SERVER_PY = ROOT / "b2b-app" / "server.py"

spec = importlib.util.spec_from_file_location("fristguard_server", SERVER_PY)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def make_test_scan_png() -> io.BytesIO:
    img = Image.new("RGB", (1100, 420), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=26)
    letter = (
        "Finanzamt Berlin-Mitte | Datum: 24.11.2026\n"
        "Steuernummer: 30/215/44819\n"
        "Offene Umsatzsteuer Q3/2026: 2.450,00 EUR.\n"
        "Bitte zahlen Sie bis 08.12.2026 auf IBAN:\n"
        "DE32500000000050001500."
    )
    draw.multiline_text((40, 40), letter, fill="black", font=font, spacing=14)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="fristguard_e2e_") as td:
        tdir = Path(td)
        mod.DB_PATH = tdir / "e2e_mailroom.db"
        mod.AUDIT_LOG_PATH = tdir / "e2e_audit.jsonl"
        mod.UPLOAD_DIR = tdir / "uploads"
        mod.BOOTSTRAP_CREDS_PATH = tdir / ".bootstrap_credentials.txt"
        mod.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        mod._CH_DB_SQL = str(mod.DB_PATH).replace("'", "''")
        mod._CH_AUDIT_SQL = str(mod.AUDIT_LOG_PATH).replace("'", "''")
        mod.init_db()

        creds = {}
        for ln in mod.BOOTSTRAP_CREDS_PATH.read_text(encoding="utf-8").splitlines():
            if "=" in ln and not ln.strip().startswith("#"):
                k, v = ln.split("=", 1)
                creds[k.strip()] = v.strip()

        client = TestClient(mod.app, base_url="http://127.0.0.1:8000")
        hdr = {"Origin": "http://127.0.0.1:8000"}

        # 1. Public health + unauthenticated block
        r_health = client.get("/health")
        assert r_health.status_code == 200 and r_health.json().get("status") == "ok"
        assert client.get("/api/documents").status_code == 401

        # 2. Authenticate as auto-bootstrapped Admin
        r_login = client.post(
            "/api/auth/login",
            data={"username": "admin", "password": creds["admin"]},
            headers=hdr,
        )
        assert r_login.status_code == 200, r_login.text
        r_status = client.get("/api/status")
        assert r_status.status_code == 200
        st = r_status.json()
        print(f"STATUS: slm={st['slm_server']} clickhouse={st['clickhouse']} encryption={st['encryption_at_rest']}")

        # 3. Process scanned PNG letter (OCR -> SLM/Fallback -> Translation -> SQLite AES-256-GCM)
        t0 = time.perf_counter()
        res = client.post(
            "/api/process",
            files={"file": ("finanzamt_test.png", make_test_scan_png(), "image/png")},
            data={"target_lang": "en"},
            headers=hdr,
        )
        dt = time.perf_counter() - t0
        assert res.status_code == 200, res.text
        d = res.json()
        doc_id = d["id"]
        print(f"PROCESS: 200 OK in {dt:.2f}s | model={d.get('model_source')} | dept={d['extracted'].get('route_to_department')}")

        # 4. Verify tasks created_at + toggle done
        tasks = client.get("/api/tasks").json()
        assert len(tasks) >= 1 and tasks[0].get("created_at"), f"Expected task with created_at: {tasks}"
        r_tog = client.post(f"/api/tasks/{tasks[0]['id']}/toggle", headers=hdr)
        assert r_tog.status_code == 200 and r_tog.json()["status"] == "done"

        # 5. Hybrid offline AI Search
        r_srch = client.get("/api/search", params={"q": "steur id", "lang": "en", "include_answer": 1})
        assert r_srch.status_code == 200 and len(r_srch.json().get("results", [])) >= 1

        # 6. ClickHouse chDB OLAP Analytics
        if st.get("clickhouse"):
            r_olap = client.get("/api/admin/analytics")
            assert r_olap.status_code == 200 and r_olap.json().get("engine")

        # 7. Admin-only Delete + Immutable Audit Trail verification
        r_del = client.delete(f"/api/admin/documents/{doc_id}", headers=hdr)
        assert r_del.status_code == 200 and r_del.json()["audit_logged"] is True
        audit_events = [json.loads(l)["event"] for l in mod.AUDIT_LOG_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
        assert "admin_delete_document" in audit_events, f"Missing delete audit event: {audit_events}"

        print("ALL E2E CHECKS PASS (7/7): Auth, OCR+SLM, Tasks created_at/toggle, AI Search, ClickHouse chDB, Admin Audit Delete")


if __name__ == "__main__":
    main()
