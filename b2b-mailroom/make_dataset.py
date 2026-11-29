import json
from pathlib import Path

out_dir = Path("b2b-mailroom")

job_desc = {
    "task_description": (
        "You extract structured B2B mailroom triage data from the OCR text of an incoming official or business letter "
        "(written in German, English, or Turkish, possibly with OCR line breaks). "
        "Return one JSON object only (no markdown fences, no extra text) with exactly these 9 keys: "
        "doc_type, route_to_department, urgency, sender, reference_id, amount_due, iban, deadlines, summary_en. "
        "doc_type must be one of: tax, invoice_mahnung, contract_notice, hr_permit, customs_logistics, authority_notice, utility, bank, insurance, other. "
        "route_to_department must be one of: finance, legal, hr, operations. "
        "urgency must be one of: critical, high, normal. "
        "Use null for reference_id, amount_due, or iban if not printed. Format amount_due like '1840.00 EUR' (dot decimal, no thousands comma, ISO currency). "
        "deadlines is a list of objects {date (ISO YYYY-MM-DD), task (short English action), owner (same enum as route_to_department)}; "
        "convert relative deadlines (e.g. 'within 14 days') to YYYY-MM-DD using the letter's printed date; return [] if purely informational or auto-debited with no action needed. "
        "summary_en is 1 concise English sentence."
    ),
    "llm_as_a_judge_instructions": (
        "Compare the predicted JSON with the reference field by field across the 9 keys: "
        "doc_type, route_to_department, urgency, sender, reference_id, amount_due, iban, deadlines (dates and actions match in meaning), and summary_en (matches core meaning). "
        "Output the fraction of matching criteria between 0 and 1 inside score tags, for example <score>0.89</score>."
    ),
    "synthetic_data_generation_instructions": (
        "Each input is realistic OCR plain text of an incoming B2B official or business letter received by a European/German SMB. "
        "Include a realistic sender header, letter date, reference/file number (Aktenzeichen, StNr, Rechnungsnr, Ref, etc.), body text, optional payment amount and IBAN, and deadline phrasing. "
        "Cover German (about 60%), English (about 25%), and Turkish (about 15%) letters across categories: "
        "Finanzamt/tax notices, supplier Mahnung/overdue invoices, customs/DHL/freight logistics claims, Ausländerbehörde/AOK/HR permits, "
        "commercial lease/SaaS contract terminations, Ordnungsamt/GDPR authority notices, business banking KYC, commercial insurance, and informational/auto-debit letters with NO deadline. "
        "Vary date styles (DD.MM.YYYY, YYYY-MM-DD, DD/MM/YYYY) and include both explicit deadline dates and relative deadlines ('innerhalb von 14 Tagen', 'within 7 days', '10 gün içinde') calculated accurately from the letter date."
    ),
}

(out_dir / "job_description.json").write_text(
    json.dumps(job_desc, indent=2, ensure_ascii=False)
)

config_yaml = """base:
  task: question-answering
  student_model_name: Qwen3.5-2B
  teacher_model_name: zai.glm-5.3-low-thinking
  llm_num_parallel_requests: 32
tuning:
  num_train_epochs: 2
  per_device_train_batch_size: 4
  gradient_accumulation_steps: 4
  learning_rate: 0.0002
evaluation:
  llm_as_a_judge_model_name: zai.glm-5.3-low-thinking
synthgen:
  train_generation_target: 1500
  output_is_json: true
  mutators:
  - name: category
    values:
    - a German Finanzamt tax notice or enforcement warning
    - an overdue supplier invoice or Mahnung with IBAN and payment deadline
    - an HR or immigration work permit notice for an employee
    - a customs hold, freight damage claim, or logistics delivery notice
    - a commercial contract termination, price hike, or legal cease-and-desist letter
    - an informational or SEPA auto-debit notice that has NO action deadline
    target_distribution:
    - 2
    - 2.5
    - 1.5
    - 2
    - 2
    - 2
  - name: language
    values:
    - written in formal German
    - written in English
    - written in Turkish
    target_distribution:
    - 6
    - 2.5
    - 1.5
  - name: deadline_style
    values:
    - with an explicit deadline date printed in EU format (DD.MM.YYYY)
    - with a relative deadline such as within 7, 10, or 14 days from the letter date
    - with no action deadline required
    target_distribution:
    - 4
    - 3
    - 2
  validation_instructions: >-
    Re-derive the JSON from the letter text and reject the example if any fail:
    (1) output is not valid JSON with the exact 9 keys;
    (2) sender, reference_id, amount_due, or iban invents values not present in the input;
    (3) a relative deadline is converted to the wrong YYYY-MM-DD date relative to the letter date;
    (4) deadlines is non-empty when the letter clearly says no action is required or payment is auto-debited via SEPA;
    (5) route_to_department does not match the responsible team (finance, legal, hr, operations).
"""

(out_dir / "config.yaml").write_text(config_yaml)

def row(user_text, ans_dict):
    return json.dumps({
        "messages": [
            {"role": "user", "content": user_text},
            {"role": "assistant", "content": json.dumps(ans_dict, ensure_ascii=False)}
        ]
    }, ensure_ascii=False)

train_examples = [
    (
        "Finanzamt Berlin-Mitte | Datum: 20.11.2026 | Steuernummer: 30/215/44819\nErinnerung zur Abgabe der Umsatzsteuer-Voranmeldung Q3/2026.\nBitte reichen Sie die Erklärung bis spätestens 04.12.2026 ein, sonst wird ein Verspätungszuschlag von 250 EUR festgesetzt.",
        {"doc_type": "tax", "route_to_department": "finance", "urgency": "critical", "sender": "Finanzamt Berlin-Mitte", "reference_id": "30/215/44819", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-04", "task": "Submit Q3/2026 VAT advance return", "owner": "finance"}], "summary_en": "Finanzamt reminder to submit Q3/2026 VAT return by 2026-12-04 to avoid a 250 EUR late penalty."}
    ),
    (
        "Kanzlei Weber & Partner | 18.11.2026 | Az: 2026-KW-991\nBetreff: Letzte Mahnung vor gerichtlichem Mahnverfahren\nRechnung Nr. RE-4410 vom 01.10.2026 über 1.840,00 EUR ist unbezahlt. Zahlen Sie innerhalb von 10 Tagen auf IBAN DE89370400440532013000.",
        {"doc_type": "invoice_mahnung", "route_to_department": "finance", "urgency": "critical", "sender": "Kanzlei Weber & Partner", "reference_id": "2026-KW-991", "amount_due": "1840.00 EUR", "iban": "DE89370400440532013000", "deadlines": [{"date": "2026-11-28", "task": "Pay overdue invoice RE-4410 (1840.00 EUR) before court dunning", "owner": "finance"}], "summary_en": "Final payment warning from Kanzlei Weber & Partner for 1840.00 EUR due within 10 days."}
    ),
    (
        "Landesamt für Einwanderung Berlin | 24.11.2026 | Geschäftszeichen: LEA-88312\nMitarbeiter: Mehmet Yilmaz. Für die Verlängerung der Blauen Karte EU fehlen noch die aktuelle Gehaltsabrechnung und der Arbeitsvertrag. Bitte bis zum 15.12.2026 nachreichen.",
        {"doc_type": "hr_permit", "route_to_department": "hr", "urgency": "high", "sender": "Landesamt für Einwanderung Berlin", "reference_id": "LEA-88312", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-15", "task": "Submit salary slip and employment contract for Mehmet Yilmaz EU Blue Card", "owner": "hr"}], "summary_en": "Immigration office requests missing salary slip and contract for employee Mehmet Yilmaz by 2026-12-15."}
    ),
    (
        "Hauptzollamt Hamburg | Datum: 25.11.2026 | Vorgang: ZOLL-7721-HH\nSendung #44192 aus Türkei (Textilien) wurde zur Zollprüfung angehalten. Bitte Handelsrechnung und Ursprungszeugnis innerhalb von 7 Tagen vorlegen.",
        {"doc_type": "customs_logistics", "route_to_department": "operations", "urgency": "critical", "sender": "Hauptzollamt Hamburg", "reference_id": "ZOLL-7721-HH", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-02", "task": "Provide commercial invoice and certificate of origin for shipment #44192", "owner": "operations"}], "summary_en": "Hamburg customs held textile shipment #44192 and requires commercial invoice and origin certificate within 7 days."}
    ),
    (
        "Gewerbeimmobilien Nord GmbH | 22.11.2026 | Mietobjekt: Lagerhalle 4\nKündigung des Mietvertrags zum 31.03.2027 gemäß § 580a BGB. Widerspruch gegen die Räumungsfrist ist bis 15.01.2027 schriftlich einzureichen.",
        {"doc_type": "contract_notice", "route_to_department": "legal", "urgency": "high", "sender": "Gewerbeimmobilien Nord GmbH", "reference_id": "Lagerhalle 4", "amount_due": None, "iban": None, "deadlines": [{"date": "2027-01-15", "task": "File written objection if contesting warehouse lease termination", "owner": "legal"}, {"date": "2027-03-31", "task": "Vacate warehouse Lagerhalle 4 if lease ends", "owner": "legal"}], "summary_en": "Commercial lease termination notice for Lagerhalle 4 effective 2027-03-31 with objection deadline 2027-01-15."}
    ),
    (
        "ARD ZDF Deutschlandradio Beitragsservice | 19.11.2026 | Beitragsnummer: 551 902 114\nFestsetzungsbescheid für Betriebsstätte: Rückständige Rundfunkbeiträge 118,16 EUR. Zahlbar bis 10.12.2026. IBAN: DE44500502010000123456.",
        {"doc_type": "authority_notice", "route_to_department": "finance", "urgency": "high", "sender": "ARD ZDF Deutschlandradio Beitragsservice", "reference_id": "551 902 114", "amount_due": "118.16 EUR", "iban": "DE44500502010000123456", "deadlines": [{"date": "2026-12-10", "task": "Pay 118.16 EUR broadcasting fee assessment", "owner": "finance"}], "summary_en": "Broadcasting fee assessment of 118.16 EUR for business premises due by 2026-12-10."}
    ),
    (
        "BGHW Berufsgenossenschaft | 15.11.2026 | Mitglieds-Nr: BG-99012\nAllgemeine Information zur neuen Sicherheitsrichtlinie ab 2027. Dieses Schreiben dient nur Ihrer Kenntnisnahme; es ist keine Antwort erforderlich.",
        {"doc_type": "authority_notice", "route_to_department": "hr", "urgency": "normal", "sender": "BGHW Berufsgenossenschaft", "reference_id": "BG-99012", "amount_due": None, "iban": None, "deadlines": [], "summary_en": "Informational update from BGHW regarding 2027 workplace safety guidelines; no action required."}
    ),
    (
        "Stadtwerke München | 21.11.2026 | Vertragskonto: SWM-330198\nJahresabrechnung Strom Büro: Guthaben von 215,40 EUR wird bis 05.12.2026 auf Ihr Konto erstattet. Keine Zahlung nötig.",
        {"doc_type": "utility", "route_to_department": "finance", "urgency": "normal", "sender": "Stadtwerke München", "reference_id": "SWM-330198", "amount_due": None, "iban": None, "deadlines": [], "summary_en": "Annual electricity statement shows a 215.40 EUR credit refund by 2026-12-05; no payment required."}
    ),
    (
        "DHL Freight GmbH | 26.11.2026 | Ref: DHL-CLM-554\nTransportschaden-Meldung Palette #12: Um Ihren Schadensersatzanspruch zu sichern, müssen alle Fotos und das Übergabeprotokoll bis 01.12.2026 eingereicht werden.",
        {"doc_type": "customs_logistics", "route_to_department": "operations", "urgency": "critical", "sender": "DHL Freight GmbH", "reference_id": "DHL-CLM-554", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-01", "task": "Submit damage photos and handover protocol for pallet #12", "owner": "operations"}], "summary_en": "DHL Freight requires damage photos and handover report by 2026-12-01 to preserve claim rights."}
    ),
    (
        "Anadolu Lojistik A.Ş. | Tarih: 24.11.2026 | Dosya No: ANL-2026-308\nBerlin deposuna gelen 4 palet yedek parça için gümrük beyannamesi eksiktir. Ek cezai ardiye ücreti oluşmaması için evrakları 5 gün içinde iletiniz.",
        {"doc_type": "customs_logistics", "route_to_department": "operations", "urgency": "critical", "sender": "Anadolu Lojistik A.Ş.", "reference_id": "ANL-2026-308", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-11-29", "task": "Send missing customs declaration for 4 spare-parts pallets", "owner": "operations"}], "summary_en": "Anadolu Lojistik requires missing customs documents for 4 Berlin warehouse pallets within 5 days."}
    ),
    (
        "AOK Nordost | 20.11.2026 | Betriebsnummer: 88412093\nFehlende Jahresmeldung für Mitarbeiterin Anna Schmidt. Bitte übermitteln Sie die Meldung über SV-Meldeportal bis zum 11.12.2026.",
        {"doc_type": "hr_permit", "route_to_department": "hr", "urgency": "high", "sender": "AOK Nordost", "reference_id": "88412093", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-11", "task": "Submit annual social insurance report for Anna Schmidt", "owner": "hr"}], "summary_en": "AOK Nordost requests missing annual social insurance filing for Anna Schmidt by 2026-12-11."}
    ),
    (
        "Amtsgericht Charlottenburg - Handelsregister | 17.11.2026 | HRB 214590 B\nZwischenverfügung: Der eingereichte Gesellschafterbeschluss ist unvollständig. Notarielle Ergänzung innerhalb von 14 Tagen ab Datum dieses Schreibens einreichen.",
        {"doc_type": "authority_notice", "route_to_department": "legal", "urgency": "critical", "sender": "Amtsgericht Charlottenburg", "reference_id": "HRB 214590 B", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-01", "task": "Submit notarized supplement to commercial register HRB 214590 B", "owner": "legal"}], "summary_en": "Commercial register interim order requiring notarized shareholder resolution supplement within 14 days."}
    ),
    (
        "Telekom Deutschland Geschäftskunden | 22.11.2026 | Buchungskonto: 99102837\nRechnung November 2026: 189,90 EUR. Der Betrag wird am 02.12.2026 per SEPA-Lastschrift eingezogen.",
        {"doc_type": "utility", "route_to_department": "finance", "urgency": "normal", "sender": "Telekom Deutschland", "reference_id": "99102837", "amount_due": "189.90 EUR", "iban": None, "deadlines": [], "summary_en": "Telekom November business invoice for 189.90 EUR will be auto-debited via SEPA on 2026-12-02."}
    ),
    (
        "Datenschutzbeauftragter Berlin | 18.11.2026 | Aktenzeichen: BlnBDI-402/26\nAuskunftsersuchen nach Art. 15 DSGVO eines ehemaligen Bewerbers. Bitte nehmen Sie innerhalb von 21 Tagen Stellung.",
        {"doc_type": "authority_notice", "route_to_department": "legal", "urgency": "critical", "sender": "Datenschutzbeauftragter Berlin", "reference_id": "BlnBDI-402/26", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-09", "task": "Respond to Berlin Data Protection Authority on GDPR Art. 15 inquiry", "owner": "legal"}], "summary_en": "Berlin GDPR authority inquiry regarding former applicant data access request; response due within 21 days."}
    ),
    (
        "Ege Tekstil Tedarik Ltd. | Tarih: 23.11.2026 | Fatura No: EGE-774\nVadesi geçmiş 2.450,00 EUR tutarındaki bakiye için son ödeme hatırlatmasıdır. Lütfen 08.12.2026 tarihine kadar TR120006200012340006295812 hesabına ödeyiniz.",
        {"doc_type": "invoice_mahnung", "route_to_department": "finance", "urgency": "critical", "sender": "Ege Tekstil Tedarik Ltd.", "reference_id": "EGE-774", "amount_due": "2450.00 EUR", "iban": "TR120006200012340006295812", "deadlines": [{"date": "2026-12-08", "task": "Pay overdue invoice EGE-774 (2450.00 EUR)", "owner": "finance"}], "summary_en": "Final payment reminder from Ege Tekstil for 2450.00 EUR due by 2026-12-08."}
    ),
    (
        "Finanzkasse Hamburg | 26.11.2026 | Steuernummer: 42/710/00912\nVollstreckungsankündigung! Offene Körperschaftsteuer 3.200,00 EUR. Zahlung bis 03.12.2026 an DE70200000000020001500, sonst Kontopfändung.",
        {"doc_type": "tax", "route_to_department": "finance", "urgency": "critical", "sender": "Finanzkasse Hamburg", "reference_id": "42/710/00912", "amount_due": "3200.00 EUR", "iban": "DE70200000000020001500", "deadlines": [{"date": "2026-12-03", "task": "Pay 3200.00 EUR corporate tax immediately to prevent account seizure", "owner": "finance"}], "summary_en": "Urgent tax enforcement warning for 3200.00 EUR corporate tax due by 2026-12-03."}
    ),
    (
        "Spedition Meyer Logistik | OCR-Scan 24.11.2026 | Lieferschein LS-9021\n2 Paletten beschädigt angeliefert bei Tor 3. Bitte Reparaturfreigabe oder Ersatzlieferung bis 30.11.2026 bestätigen.",
        {"doc_type": "customs_logistics", "route_to_department": "operations", "urgency": "high", "sender": "Spedition Meyer Logistik", "reference_id": "LS-9021", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-11-30", "task": "Confirm repair approval or replacement for damaged pallets at Gate 3", "owner": "operations"}], "summary_en": "Delivery note LS-9021 reports 2 damaged pallets and requests confirmation by 2026-11-30."}
    ),
    (
        "CloudHost EU GmbH | Date: 2026-11-22 | Contract: CH-9981\nNotice of price adjustment: Starting 2027-01-01 monthly fee increases to 299 EUR. Special termination right expires on 2026-12-18.",
        {"doc_type": "contract_notice", "route_to_department": "legal", "urgency": "high", "sender": "CloudHost EU GmbH", "reference_id": "CH-9981", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-18", "task": "Decide and exercise special termination right before price hike", "owner": "legal"}], "summary_en": "CloudHost EU price increase notice with special contract termination deadline on 2026-12-18."}
    ),
    (
        "IHK Berlin | 14.11.2026 | Ident-Nr: IHK-110294\nEinladung zum Unternehmertreffen am 12.12.2026. Eine Teilnahme ist freiwillig.",
        {"doc_type": "other", "route_to_department": "operations", "urgency": "normal", "sender": "IHK Berlin", "reference_id": "IHK-110294", "amount_due": None, "iban": None, "deadlines": [], "summary_en": "Voluntary invitation from IHK Berlin to a business networking event on 2026-12-12."}
    ),
    (
        "Ordnungsamt Mitte | 23.11.2026 | Az: OA-5512-2026\nBußgeldbescheid wegen fehlender Baustellenabsicherung: 450,00 EUR. Einspruchsfrist: 14 Tage ab Zustellung. Zahlung an IBAN DE21100500000190551200.",
        {"doc_type": "authority_notice", "route_to_department": "legal", "urgency": "critical", "sender": "Ordnungsamt Mitte", "reference_id": "OA-5512-2026", "amount_due": "450.00 EUR", "iban": "DE21100500000190551200", "deadlines": [{"date": "2026-12-07", "task": "File objection or pay 450.00 EUR municipal fine", "owner": "legal"}], "summary_en": "450.00 EUR fine from Ordnungsamt Mitte with 14-day objection or payment deadline."}
    ),
    (
        "Deutsche Bank Firmenkunden | 21.11.2026 | Konto: DE09100700000112233445\nAktualisierung der wirtschaftlich Berechtigten (KYC/GwG) erforderlich. Bitte Formular bis 20.12.2026 unterschrieben zurücksenden, sonst Kontoeinschränkung.",
        {"doc_type": "bank", "route_to_department": "finance", "urgency": "critical", "sender": "Deutsche Bank Firmenkunden", "reference_id": "DE09100700000112233445", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-20", "task": "Return signed KYC beneficial owner update form to Deutsche Bank", "owner": "finance"}], "summary_en": "Deutsche Bank requires signed KYC beneficial ownership form by 2026-12-20 to avoid account restriction."}
    ),
    (
        "Krankenkasse TK | 19.11.2026 | Ref: TK-44901\nBeitragsnachweis für Dezember 2026 in Höhe von 4.120,50 EUR fällig am 28.12.2026. Wird per Lastschrift eingezogen.",
        {"doc_type": "hr_permit", "route_to_department": "finance", "urgency": "normal", "sender": "Techniker Krankenkasse", "reference_id": "TK-44901", "amount_due": "4120.50 EUR", "iban": None, "deadlines": [], "summary_en": "TK health insurance contribution of 4120.50 EUR will be collected via direct debit on 2026-12-28."}
    ),
    (
        "Rechtsanwalt Dr. Klein | 27.11.2026 | Mandat: 882/26\nAbmahnung wegen Markenrechtsverletzung. Unterlassungserklärung muss bis spätestens 04.12.2026 unterzeichnet vorliegen.",
        {"doc_type": "contract_notice", "route_to_department": "legal", "urgency": "critical", "sender": "Rechtsanwalt Dr. Klein", "reference_id": "882/26", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-04", "task": "Review and respond to trademark cease-and-desist letter", "owner": "legal"}], "summary_en": "Urgent trademark cease-and-desist notice demanding signed declaration by 2026-12-04."}
    ),
    (
        "EuroFreight UK Ltd | Date: 2026-11-25 | Ref: EF-9920\nCustoms clearance fee of 320.00 EUR for shipment #UK-402 must be settled by 2026-12-05 to IBAN GB29NWBK60161331926819.",
        {"doc_type": "customs_logistics", "route_to_department": "finance", "urgency": "high", "sender": "EuroFreight UK Ltd", "reference_id": "EF-9920", "amount_due": "320.00 EUR", "iban": "GB29NWBK60161331926819", "deadlines": [{"date": "2026-12-05", "task": "Pay 320.00 EUR customs clearance fee for shipment #UK-402", "owner": "finance"}], "summary_en": "EuroFreight UK requests 320.00 EUR customs clearance fee by 2026-12-05."}
    ),
    (
        "Allianz Gewerbeversicherung | 22.11.2026 | Police: ALZ-772190\nBeitragsrechnung Betriebshaftpflicht: 890,00 EUR fällig bis 15.12.2026. IBAN: DE55700202700012345678.",
        {"doc_type": "insurance", "route_to_department": "finance", "urgency": "high", "sender": "Allianz Gewerbeversicherung", "reference_id": "ALZ-772190", "amount_due": "890.00 EUR", "iban": "DE55700202700012345678", "deadlines": [{"date": "2026-12-15", "task": "Pay 890.00 EUR business liability insurance premium", "owner": "finance"}], "summary_en": "Allianz business liability insurance invoice of 890.00 EUR due by 2026-12-15."}
    ),
]

test_examples = [
    (
        "Finanzamt Frankfurt am Main | 24.11.2026 | StNr: 014/228/99104\nFestsetzung eines Verspätungszuschlags: 310,00 EUR. Zahlbar bis 14.12.2026 auf IBAN DE32500000000050001500.",
        {"doc_type": "tax", "route_to_department": "finance", "urgency": "critical", "sender": "Finanzamt Frankfurt am Main", "reference_id": "014/228/99104", "amount_due": "310.00 EUR", "iban": "DE32500000000050001500", "deadlines": [{"date": "2026-12-14", "task": "Pay 310.00 EUR late filing penalty to Finanzamt", "owner": "finance"}], "summary_en": "Finanzamt Frankfurt assessed a 310.00 EUR late penalty due by 2026-12-14."}
    ),
    (
        "BüroCenter Rhein GmbH | 21.11.2026 | Rechnungsnr: BC-2026-990\n2. Mahnung: Offener Betrag 745,50 EUR. Bitte zahlen Sie innerhalb von 7 Tagen an IBAN DE66370400440532019999.",
        {"doc_type": "invoice_mahnung", "route_to_department": "finance", "urgency": "critical", "sender": "BüroCenter Rhein GmbH", "reference_id": "BC-2026-990", "amount_due": "745.50 EUR", "iban": "DE66370400440532019999", "deadlines": [{"date": "2026-11-28", "task": "Pay overdue invoice BC-2026-990 (745.50 EUR)", "owner": "finance"}], "summary_en": "Second payment reminder for 745.50 EUR due within 7 days."}
    ),
    (
        "Ausländerbehörde München | 25.11.2026 | Az: ABH-M-7712\nArbeitserlaubnis für Bewerberin Elena Petrova: Es fehlt die unterschriebene Stellenbeschreibung. Frist: 16.12.2026.",
        {"doc_type": "hr_permit", "route_to_department": "hr", "urgency": "high", "sender": "Ausländerbehörde München", "reference_id": "ABH-M-7712", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-16", "task": "Submit signed job description for Elena Petrova work permit", "owner": "hr"}], "summary_en": "Munich immigration office requires signed job description for Elena Petrova by 2026-12-16."}
    ),
    (
        "Zollamt Flughafen Köln | 26.11.2026 | Ref: ZA-CGN-883\nLuftfrachtsendung AWB-90123 benötigt EORI-Bestätigung und Packliste bis spätestens 02.12.2026, sonst Rücksendung.",
        {"doc_type": "customs_logistics", "route_to_department": "operations", "urgency": "critical", "sender": "Zollamt Flughafen Köln", "reference_id": "ZA-CGN-883", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-02", "task": "Send EORI confirmation and packing list for AWB-90123", "owner": "operations"}], "summary_en": "Cologne airport customs requires EORI confirmation and packing list by 2026-12-02 to prevent return."}
    ),
    (
        "LogiFleet Leasing | 18.11.2026 | Vertrag: LF-3302\nInformation über automatische Verlängerung der Fahrzeugflotte um 12 Monate ab 01.04.2027. Kündigungsfrist endet am 31.12.2026.",
        {"doc_type": "contract_notice", "route_to_department": "legal", "urgency": "high", "sender": "LogiFleet Leasing", "reference_id": "LF-3302", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-31", "task": "Send termination notice if not renewing fleet lease LF-3302", "owner": "legal"}], "summary_en": "Fleet lease LF-3302 auto-renews unless terminated in writing by 2026-12-31."}
    ),
    (
        "Vattenfall Europe Business | 20.11.2026 | Kunden-Nr: VF-88210\nBestätigung Ihres Tarifwechsels ab 01.01.2027. Es besteht kein weiterer Handlungsbedarf.",
        {"doc_type": "utility", "route_to_department": "finance", "urgency": "normal", "sender": "Vattenfall Europe Business", "reference_id": "VF-88210", "amount_due": None, "iban": None, "deadlines": [], "summary_en": "Confirmation of business electricity tariff change effective 2027-01-01; no action needed."}
    ),
    (
        "Barmer Firmenservice | 22.11.2026 | Ref: BRM-1102\nPrüfbericht Betriebsprüfung: Alle Sozialversicherungsbeiträge 2025 sind korrekt abgeführt. Keine Beanstandungen.",
        {"doc_type": "hr_permit", "route_to_department": "hr", "urgency": "normal", "sender": "Barmer Firmenservice", "reference_id": "BRM-1102", "amount_due": None, "iban": None, "deadlines": [], "summary_en": "Social insurance audit report confirms no discrepancies for 2025."}
    ),
    (
        "Kanzlei Hartmann | 27.11.2026 | Az: 19/26-AR\nKündigungsschutzklage eines ehemaligen Mitarbeiters zugestellt. Gerichtstermin zur Güteverhandlung: 18.12.2026. Verteidigungsanzeige bis 11.12.2026.",
        {"doc_type": "contract_notice", "route_to_department": "legal", "urgency": "critical", "sender": "Kanzlei Hartmann", "reference_id": "19/26-AR", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-11", "task": "File defense notice for unfair dismissal lawsuit", "owner": "legal"}, {"date": "2026-12-18", "task": "Attend labor court conciliation hearing", "owner": "legal"}], "summary_en": "Unfair dismissal lawsuit received; defense notice due 2026-12-11 and hearing on 2026-12-18."}
    ),
    (
        "UPS Supply Chain | 25.11.2026 | Tracking: 1Z999AA101\nEmpfänger hat Annahme verweigert. Bitte neue Zustellinstruktion bis 03.12.2026 mitteilen, sonst Lagergebühr 45 EUR/Tag.",
        {"doc_type": "customs_logistics", "route_to_department": "operations", "urgency": "critical", "sender": "UPS Supply Chain", "reference_id": "1Z999AA101", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-03", "task": "Provide new delivery instructions for refused UPS shipment", "owner": "operations"}], "summary_en": "UPS shipment refused by recipient; new instructions required by 2026-12-03 to avoid 45 EUR/day storage fees."}
    ),
    (
        "Commerzbank Business | 19.11.2026 | Konto: CB-441200\nKreditlimit-Überprüfung: Bitte aktuelle BWA Q3/2026 bis 12.12.2026 einreichen.",
        {"doc_type": "bank", "route_to_department": "finance", "urgency": "high", "sender": "Commerzbank Business", "reference_id": "CB-441200", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-12", "task": "Submit Q3/2026 BWA financial report to Commerzbank", "owner": "finance"}], "summary_en": "Commerzbank requests Q3/2026 BWA financial statement by 2026-12-12 for credit line review."}
    ),
    (
        "Stadt Köln - Gewerbeamt | 23.11.2026 | Az: GEW-K-912\nBestätigung der Gewerbeummeldung eingegangen. Gebühr von 30,00 EUR wurde bereits bar bezahlt.",
        {"doc_type": "authority_notice", "route_to_department": "legal", "urgency": "normal", "sender": "Stadt Köln - Gewerbeamt", "reference_id": "GEW-K-912", "amount_due": None, "iban": None, "deadlines": [], "summary_en": "Trade registration update confirmed; 30.00 EUR fee already paid."}
    ),
    (
        "ServerFarm AG | OCR-Text 24.11.2026 | Invoice INV-8842\n0verdue balance: 1,290.00 EUR. Please settle within 5 days to IBAN DE11500105175407320001 to prevent server suspension.",
        {"doc_type": "invoice_mahnung", "route_to_department": "finance", "urgency": "critical", "sender": "ServerFarm AG", "reference_id": "INV-8842", "amount_due": "1290.00 EUR", "iban": "DE11500105175407320001", "deadlines": [{"date": "2026-11-29", "task": "Pay 1290.00 EUR to ServerFarm AG before server suspension", "owner": "finance"}], "summary_en": "Urgent overdue invoice INV-8842 for 1290.00 EUR due within 5 days to prevent server suspension."}
    ),
    (
        "HDI Versicherung | 21.11.2026 | Schaden-Nr: HDI-2026-441\nZur Regulierung des Wasserschadens im Lager benötigen wir die Handwerkerrechnung bis zum 22.12.2026.",
        {"doc_type": "insurance", "route_to_department": "finance", "urgency": "high", "sender": "HDI Versicherung", "reference_id": "HDI-2026-441", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-22", "task": "Submit contractor repair invoice to HDI for claim HDI-2026-441", "owner": "finance"}], "summary_en": "HDI insurance requires repair invoice by 2026-12-22 to settle warehouse water damage claim."}
    ),
    (
        "Yıldız Makine Sanayi | Tarih: 25.11.2026 | Ref: YLD-550\nSipariş #912 garanti kapsamı belgesi ektedir. Herhangi bir ödeme gerekmemektedir.",
        {"doc_type": "other", "route_to_department": "operations", "urgency": "normal", "sender": "Yıldız Makine Sanayi", "reference_id": "YLD-550", "amount_due": None, "iban": None, "deadlines": [], "summary_en": "Warranty certificate attached for order #912; no payment required."}
    ),
    (
        "Finanzamt Stuttgart II | 20.11.2026 | StNr: 95/112/33401\nLohnsteuer-Anmeldung November 2026 Erinnerung: Gesetzliche Abgabefrist ist der 10.12.2026.",
        {"doc_type": "tax", "route_to_department": "finance", "urgency": "high", "sender": "Finanzamt Stuttgart II", "reference_id": "95/112/33401", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-10", "task": "File November 2026 payroll tax return", "owner": "finance"}], "summary_en": "Payroll tax filing reminder for November 2026 due by statutory deadline 2026-12-10."}
    ),
    (
        "Marmara Gümrük Müşavirliği | Tarih: 22.11.2026 | Beyanname: MGM-118\nİthalat vergisi farkı 980,00 EUR tutarındaki ödeme 10 gün içinde yapılmalıdır, aksi halde mal çekilemez.",
        {"doc_type": "customs_logistics", "route_to_department": "finance", "urgency": "critical", "sender": "Marmara Gümrük Müşavirliği", "reference_id": "MGM-118", "amount_due": "980.00 EUR", "iban": None, "deadlines": [{"date": "2026-12-02", "task": "Pay 980.00 EUR import duty difference to release goods", "owner": "finance"}], "summary_en": "Customs broker requires 980.00 EUR import tax difference within 10 days to release goods."}
    ),
    (
        "Sparkasse KölnBonn | 24.11.2026 | Ref: SPK-0092\nMonatlicher Kontoauszug November wird am 01.12.2026 elektronisch bereitgestellt. Keine Aktion erforderlich.",
        {"doc_type": "bank", "route_to_department": "finance", "urgency": "normal", "sender": "Sparkasse KölnBonn", "reference_id": "SPK-0092", "amount_due": None, "iban": None, "deadlines": [], "summary_en": "Informational notice that November bank statement will be available on 2026-12-01."}
    ),
    (
        "Rechtsanwälte Bauer | 25.11.2026 | Az: RB-502/26\nForderungseinzug gegen Kunde GastroMax GmbH: Bitte teilen Sie bis 08.12.2026 mit, ob Klage eingereicht werden soll.",
        {"doc_type": "contract_notice", "route_to_department": "legal", "urgency": "high", "sender": "Rechtsanwälte Bauer", "reference_id": "RB-502/26", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-08", "task": "Instruct Rechtsanwälte Bauer whether to sue GastroMax GmbH", "owner": "legal"}], "summary_en": "Law firm asks for instruction by 2026-12-08 on whether to file lawsuit against GastroMax GmbH."}
    ),
    (
        "GEMA Kundenservice | 22.11.2026 | Vertragsnr: GM-8123\nJahresgebühr Hintergrundmusik Showroom: 240,00 EUR zahlbar bis 19.12.2026 an DE90500105175407321111.",
        {"doc_type": "invoice_mahnung", "route_to_department": "finance", "urgency": "normal", "sender": "GEMA Kundenservice", "reference_id": "GM-8123", "amount_due": "240.00 EUR", "iban": "DE90500105175407321111", "deadlines": [{"date": "2026-12-19", "task": "Pay 240.00 EUR annual GEMA showroom music fee", "owner": "finance"}], "summary_en": "Annual GEMA showroom music license invoice of 240.00 EUR due by 2026-12-19."}
    ),
    (
        "TÜV Rheinland | 23.11.2026 | Auftrag: TUV-9910\nGabelstapler-Prüfung (UVV) im Hauptlager ist für den 05.12.2026 um 09:00 Uhr bestätigt. Bitte Zugang sicherstellen.",
        {"doc_type": "customs_logistics", "route_to_department": "operations", "urgency": "high", "sender": "TÜV Rheinland", "reference_id": "TUV-9910", "amount_due": None, "iban": None, "deadlines": [{"date": "2026-12-05", "task": "Ensure warehouse access at 09:00 for TÜV forklift inspection", "owner": "operations"}], "summary_en": "TÜV Rheinland forklift inspection confirmed for 2026-12-05 at 09:00; warehouse access required."}
    ),
]

(out_dir / "train.jsonl").write_text("\n".join(row(u, a) for u, a in train_examples) + "\n")
(out_dir / "test.jsonl").write_text("\n".join(row(u, a) for u, a in test_examples) + "\n")
print("OK! Hazirlandi:", len(train_examples), "train,", len(test_examples), "test")
