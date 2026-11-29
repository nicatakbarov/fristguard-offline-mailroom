# Demo Letters for Judges (`10 Realistic DIN 5008 DE & EN B2B Briefe`)

This folder contains **10 realistic official German (`DE`) & English (`EN`) B2B letters** modeled on authentic German **DIN 5008** business correspondence (official letterheads, address windows, metadata blocks, `FRISTSACHE` / `LETZTE MAHNUNG` / `OVERDUE` red stamps, structured IBAN payment tables, fold creases, signatures, and corporate footers):

- **5 Realistic Scanned Images (`.png`)** — rendered with subtle paper grain, fold lines, scanner skew, and red stamps so judges immediately exercise **live offline Tesseract OCR** and inspect crisp scan thumbnails in **Document Vault → Inspect Scan**.
- **5 Official Digital Letters (`.pdf`)** — clean vector DIN 5008 PDFs exercising **PyMuPDF extraction** and batch triage.

Drag and drop **1 or all 10 files at once** into **Scan & Triage** at `http://127.0.0.1:8000` (sign in with your local `admin` or `mailroom` account from `b2b-app/.bootstrap_credentials.txt`) to test batch OCR, local `Qwen3.5-2B` SLM extraction, RBAC department routing, ClickHouse OLAP analytics, Offline AI Search (`steur id`, `ServerFarm`, `UPS`, `Kanzlei Hartmann`), and the Gradium Executive Audio Briefing.

> Verified **10 / 10 (100%)** live against local Tesseract OCR + `Qwen3.5-2B` Iter 2 Q8_0 SLM (`:8080`) on Deadlines, IBANs, Amounts, Senders, and Department Routing.

| # | File | Format | Lang | Dept | Urgency | Key Edge Case Tested |
| :---: | :--- | :---: | :---: | :---: | :---: | :--- |
| 1 | `01_finance_finanzamt_frankfurt_SCAN.png` | Scanned PNG (OCR) | DE | FINANCE | Critical | German Tax ID (`StNr: 014/228/99104`), `310.00 EUR`, IBAN, due `2026-12-14` |
| 2 | `02_finance_buerocenter_mahnung_SCAN.png` | Scanned PNG (OCR) | DE | FINANCE | Critical | Final Mahnung (`745.50 EUR`), IBAN, urgent `≤ 48h` deadline `2026-11-28` |
| 3 | `03_hr_auslaenderbehoerde_muenchen_SCAN.png` | Scanned PNG (OCR) | DE | HR | High | Immigration permit deadline `2026-12-16` (visible only to `hr`/`mailroom`/`admin`) |
| 4 | `04_operations_zollamt_koeln_DE.pdf` | DIN 5008 PDF | DE | OPERATIONS | Critical | Airport customs EORI & packing list deadline `2026-12-02` |
| 5 | `05_legal_kanzlei_hartmann_lawsuit_SCAN.png` | Scanned PNG (OCR) | DE | LEGAL | Critical | **Multi-deadline** labor court lawsuit (`2026-12-11` defense & `2026-12-18` hearing) |
| 6 | `06_finance_serverfarm_overdue_EN_SCAN.png` | Scanned PNG (OCR) | EN | FINANCE | Critical | **English relative deadline** (`24.11 + 5 days` → `2026-11-29`), `1,290.00 EUR`, IBAN |
| 7 | `07_operations_ups_supply_chain_EN.pdf` | DIN 5008 PDF | EN | OPERATIONS | Critical | English logistics notice (`1Z999AA101`, `45 EUR/day` storage fee after `2026-12-03`) |
| 8 | `08_legal_rechtsanwaelte_bauer_DE.pdf` | DIN 5008 PDF | DE | LEGAL | High | Law firm claim escalation (`Az: RB-502/26`, decision due `2026-12-08`) |
| 9 | `09_operations_tuev_rheinland_DE.pdf` | DIN 5008 PDF | DE | OPERATIONS | High | Mandatory scheduled **TÜV safety inspection** (`2026-12-05`) |
| 10 | `10_finance_vattenfall_no_action_DE.pdf` | DIN 5008 PDF | DE | FINANCE | Normal | Informational tariff confirmation (**0 deadlines `[]`** — verifies no hallucinated tasks) |
