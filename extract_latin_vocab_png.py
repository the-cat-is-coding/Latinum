import json
import os
import re
import unicodedata
from pathlib import Path

from google import genai
from google.genai import types
from pydantic import BaseModel

# Map each PNG file to its target lesson (L3-1 and L3-2 merge into L3)
PNG_SOURCES = [
    ("L1", "Latin_L1.png"),
    ("L2", "Latin_L2.png"),
    ("L3", "Latin_L3-1.png"),
    ("L3", "Latin_L3-2.png"),
    ("L4", "Latin_L4.png"),
    ("L5", "Latin_L5.png"),
    ("L6", "Latin_L6.png"),
]


class VocabRow(BaseModel):
    col_1: str
    col_2: str
    col_3: str


class PageExtraction(BaseModel):
    lesson: str
    entries: list[VocabRow]


def strip_macrons(text: str) -> str:
    """Remove Latin macrons and breves while preserving German umlauts."""
    decomposed = unicodedata.normalize("NFD", text)
    without_macrons = "".join(
        ch for ch in decomposed if ch not in ("\u0304", "\u0306")
    )
    recomposed = unicodedata.normalize("NFC", without_macrons)
    return re.sub(r"\s+", " ", recomposed).strip()


def extract_png(client: genai.Client, image_path: Path, lesson: str) -> list[dict]:
    prompt = f"""
Extract ONLY the printed 3-column vocabulary table rows for {lesson} from this scan:
- col_1: column 1 text
- col_2: column 2 text
- col_3: column 3 text

Strict filtering rules:
- Ignore the page header, titles, page numbers, and blank horizontal divider rows.
- Ignore ALL handwriting: colored pen/marker/highlighter notes AND grey pencil annotations,
  whether in the margins, between blocks, or scribbled over/next to table cells.
- Only include printed vocabulary text that belongs inside the table columns.
- Use "" for any empty cell; do not guess or invent missing words.
"""
    response = client.models.generate_content(
        model="gemini-3.8-flash",
        contents=[
            types.Part.from_bytes(
                data=image_path.read_bytes(),
                mime_type="image/png",
            ),
            prompt,
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=PageExtraction,
            temperature=0,
        ),
    )

    parsed = PageExtraction.model_validate_json(response.text)
    rows: list[dict] = []
    for entry in parsed.entries:
        c1 = strip_macrons(entry.col_1)
        c2 = strip_macrons(entry.col_2)
        c3 = strip_macrons(entry.col_3)
        if not (c1 or c2 or c3):
            continue
        rows.append(
            {
                "lesson": lesson,
                "source_file": image_path.name,
                "sort_order": 0,  # Assigned globally below
                "col_1": c1,
                "col_2": c2,
                "col_3": c3,
            }
        )
    return rows


def main(
    png_dir: str = ".",
    output_file: str = "latin_vocabulary.json",
) -> None:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("Set GEMINI_API_KEY in your environment before running.")

    client = genai.Client(api_key=api_key)
    base_dir = Path(png_dir)
    all_entries: list[dict] = []

    for lesson, filename in PNG_SOURCES:
        img_path = base_dir / filename
        if not img_path.exists():
            print(f"Skipping missing file: {img_path}")
            continue

        page_rows = extract_png(client, img_path, lesson)
        for row in page_rows:
            row["sort_order"] = len(all_entries) + 1
            all_entries.append(row)
        print(f"{filename} -> {len(page_rows)} rows")

    payload = {
        "language": "la-de",
        "source": "Lernwörter Prima kompakt",
        "entries": all_entries,
    }
    Path(output_file).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Wrote {len(all_entries)} total entries to {output_file}")


if __name__ == "__main__":
    main()