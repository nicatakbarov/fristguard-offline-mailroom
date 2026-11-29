# Demo Letters for Judges (`10 Ready-to-Upload DE & EN B2B Briefe`)

Drag and drop **1 or all 10 PDFs at once** into **Scan & Triage** at `http://127.0.0.1:8000` (login as `admin` / `admin123` or `mailroom` / `mail123`) to test batch OCR, local SLM extraction, RBAC department routing, ClickHouse OLAP analytics, Offline AI Search (`steur id`, `ServerFarm`, `UPS`, `Kanzlei Hartmann`), and the Gradium Executive Audio Briefing.

| # | File | Lang | Dept | Urgency | Key Edge Case Tested |
| :---: | :--- | :---: | :---: | :---: | :--- |
| 1 | `01_finance_finanzamt_frankfurt_DE.pdf` | DE | FINANCE | Critical | German Tax ID (`StNr: 014/228/99104`), `310.00 EUR`, IBAN, due `2026-12-14` |
| 2 | `02_finance_buerocenter_mahnung_DE.pdf` | DE | FINANCE | Critical | Final Mahnung (`745.50 EUR`), IBAN, urgent `≤ 48h` deadline `2026-11-28` |
| 3 | `03_hr_auslaenderbehoerde_muenchen_DE.pdf` | DE | HR | High | Immigration permit deadline `2026-12-16` (visible only to `hr`/`mailroom`/`admin`) |
| 4 | `04_operations_zollamt_koeln_DE.pdf` | DE | OPERATIONS | Critical | Airport customs EORI & packing list deadline `2026-12-02` |
| 5 | `05_legal_kanzlei_hartmann_lawsuit_DE.pdf` | DE | LEGAL | Critical | **Multi-deadline** labor court lawsuit (`2026-12-11` defense & `2026-12-18` hearing) |
| 6 | `06_finance_serverfarm_overdue_EN.pdf` | EN | FINANCE | Critical | **English relative deadline** (`24.11 + 5 days` → `2026-11-29`), OCR noise (`0verdue`), `1,290.00 EUR`, IBAN |
| 7 | `07_operations_ups_supply_chain_EN.pdf` | EN | OPERATIONS | Critical | English logistics notice (`1Z999AA101`, `45 EUR/day` storage fee after `2026-12-03`) |
| 8 | `08_legal_rechtsanwaelte_bauer_DE.pdf` | DE | LEGAL | High | Law firm claim escalation (`Az: RB-502/26`, decision due `2026-12-08`) |
| 9 | `09_operations_tuev_rheinland_DE.pdf` | DE | OPERATIONS | High | Mandatory scheduled **TÜV safety inspection** (`2026-12-05`) |
| 10 | `10_finance_vattenfall_no_action_DE.pdf` | DE | FINANCE | Normal | Informational tariff confirmation (**0 deadlines `[]`** — verifies no hallucinated tasks) |
