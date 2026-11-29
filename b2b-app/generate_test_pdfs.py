"""Generate 20 realistic multilingual B2B test letter PDFs from b2b-mailroom/test.jsonl."""
import json
import pathlib
import re
import fitz

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "b2b-mailroom" / "test.jsonl"
OUT_DIR = ROOT / "test-20-letters"

FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    font_path = next((p for p in FONT_CANDIDATES if pathlib.Path(p).exists()), None)
    rows = [json.loads(ln) for ln in SRC.read_text(encoding="utf-8").splitlines() if ln.strip()]

    manifest = []
    for i, row in enumerate(rows, 1):
        msgs = row["messages"]
        letter_text = next(m["content"] for m in msgs if m["role"] == "user")
        expected = json.loads(next(m["content"] for m in msgs if m["role"] == "assistant"))
        slug = re.sub(r"[^a-z0-9]+", "_", (expected.get("sender") or f"letter_{i}").lower()).strip("_")[:28]
        fname = f"{i:02d}_{expected.get('route_to_department', 'ops')}_{slug}.pdf"

        lines = [ln for ln in letter_text.splitlines() if ln.strip()]
        header_line = lines[0] if lines else expected.get("sender", "")
        body_lines = "\n".join(lines[1:]) if len(lines) > 1 else ""

        doc = fitz.open()
        page = doc.new_page(width=595, height=842)
        fname_key = "helv"
        if font_path:
            page.insert_font(fontname="uni", fontfile=font_path)
            fname_key = "uni"
        page.draw_rect(fitz.Rect(42, 42, 553, 86), color=(0.21, 0.15, 0.8), fill=(0.96, 0.95, 0.99))
        page.insert_textbox(fitz.Rect(52, 52, 543, 84), header_line, fontsize=11.5, fontname=fname_key, color=(0.12, 0.12, 0.22))
        page.draw_line((42, 96), (553, 96), color=(0.82, 0.82, 0.88), width=0.8)
        page.insert_textbox(fitz.Rect(50, 114, 545, 760), body_lines or header_line, fontsize=11.5, fontname=fname_key, lineheight=1.5, color=(0.1, 0.1, 0.14))
        if font_path:
            doc.subset_fonts()
        doc.save(str(OUT_DIR / fname), garbage=4, deflate=True)
        doc.close()
        manifest.append({"idx": i, "file": fname, "expected": expected, "text": letter_text})

    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Generated {len(manifest)} PDFs in {OUT_DIR}")


if __name__ == "__main__":
    main()
