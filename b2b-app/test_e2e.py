import importlib.util, io, json, time
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from fastapi.testclient import TestClient

spec = importlib.util.spec_from_file_location("server", Path("b2b-app/server.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
client = TestClient(mod.app)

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
buf = io.BytesIO(); img.save(buf, format="PNG"); buf.seek(0)

print("HEALTH:", client.get("/health").json())
t0 = time.perf_counter()
res = client.post("/api/process", files={"file": ("test_letter.png", buf, "image/png")}, data={"target_lang": "tr"})
dt = time.perf_counter() - t0
print(f"STATUS: {res.status_code} | UMUMI VAXT: {dt:.2f} san")
d = res.json()
print("MODEL:", d.get("model_source"), "| SLM ms:", d.get("latency_ms"))
print("EXTRACTED:", json.dumps(d.get("extracted"), ensure_ascii=False, indent=2))
print("TR TERCUME:\n" + d.get("translations", {}).get("tr", ""))
