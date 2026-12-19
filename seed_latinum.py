import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def lesson_sort_key(title: str) -> tuple[int, str]:
    match = re.search(r"(\d+)", title)
    if match:
        return (int(match.group(1)), title)
    return (999, title)


class SupabaseRestClient:
    def __init__(self, url: str, api_key: str) -> None:
        self.base_url = url.rstrip("/") + "/rest/v1"
        self.headers = {
            "apikey": api_key,
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        }

    def request(
        self,
        method: str,
        path: str,
        payload: object | None = None,
        extra_prefer: str | None = None,
    ) -> object:
        headers = dict(self.headers)
        if extra_prefer:
            headers["Prefer"] = extra_prefer

        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        req = Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urlopen(req) as resp:
                body = resp.read().decode("utf-8")
                return json.loads(body) if body else None
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Supabase {method} {path} failed ({exc.code}): {detail}") from exc

    def upsert_unit(self, title: str, sort_order: int) -> int:
        rows = self.request(
            "POST",
            "/latinum_units?on_conflict=title",
            [{"title": title, "sort_order": sort_order}],
            extra_prefer="resolution=merge-duplicates,return=representation",
        )
        if rows:
            return int(rows[0]["id"])

        existing = self.request("GET", f"/latinum_units?title=eq.{title}&select=id")
        if existing:
            return int(existing[0]["id"])
        raise RuntimeError(f"Could not resolve unit id for {title!r}")

    def upsert_lesson(self, unit_id: int, title: str, sort_order: int) -> int:
        rows = self.request(
            "POST",
            "/latinum_lessons?on_conflict=unit_id,title",
            [{"unit_id": unit_id, "title": title, "sort_order": sort_order}],
            extra_prefer="resolution=merge-duplicates,return=representation",
        )
        if rows:
            return int(rows[0]["id"])

        existing = self.request(
            "GET",
            f"/latinum_lessons?unit_id=eq.{unit_id}&title=eq.{title}&select=id",
        )
        if existing:
            return int(existing[0]["id"])
        raise RuntimeError(f"Could not resolve lesson id for {title!r}")

    def replace_lesson_words(self, lesson_id: int, entries: list[dict]) -> int:
        # Clear existing words for this lesson before re-seeding so re-runs stay clean.
        # Note: if you already have progress rows, back them up or export first.
        self.request("DELETE", f"/latinum_words?lesson_id=eq.{lesson_id}", extra_prefer="return=minimal")

        payload = [
            {
                "lesson_id": lesson_id,
                "sort_order": int(item.get("sort_order") or idx),
                "col_1": (item.get("col_1") or "").strip(),
                "col_2": (item.get("col_2") or "").strip(),
                "col_3": (item.get("col_3") or "").strip(),
            }
            for idx, item in enumerate(entries, start=1)
            if (item.get("col_1") or "").strip() or (item.get("col_3") or "").strip()
        ]

        if not payload:
            return 0

        # Insert in chunks of 100
        inserted = 0
        for i in range(0, len(payload), 100):
            chunk = payload[i : i + 100]
            self.request("POST", "/latinum_words", chunk, extra_prefer="return=minimal")
            inserted += len(chunk)
        return inserted


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Latinum vocabulary into Supabase.")
    parser.add_argument("json_file", nargs="?", default="latin_vocabulary.json")
    parser.add_argument("--unit", default=None, help="Override unit title (defaults to JSON source)")
    args = parser.parse_args()

    supabase_url = os.environ.get("SUPABASE_URL", "https://wbkpvtjkpsfzbzyiqggf.supabase.co")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if not service_key:
        print("Set SUPABASE_SERVICE_ROLE_KEY in your environment before seeding.", file=sys.stderr)
        sys.exit(1)

    data = json.loads(Path(args.json_file).read_text(encoding="utf-8"))
    entries = data.get("entries", [])
    if not entries:
        print(f"No entries found in {args.json_file}", file=sys.stderr)
        sys.exit(1)

    unit_title = (args.unit or data.get("source") or "Prima kompakt").strip()

    grouped: dict[str, list[dict]] = {}
    for entry in entries:
        lesson_title = (entry.get("lesson") or "L1").strip()
        grouped.setdefault(lesson_title, []).append(entry)

    client = SupabaseRestClient(supabase_url, service_key)
    unit_id = client.upsert_unit(unit_title, sort_order=1)
    print(f"Unit '{unit_title}' -> id={unit_id}")

    total_words = 0
    for lesson_idx, lesson_title in enumerate(sorted(grouped.keys(), key=lesson_sort_key), start=1):
        lesson_id = client.upsert_lesson(unit_id, lesson_title, sort_order=lesson_idx)
        count = client.replace_lesson_words(lesson_id, grouped[lesson_title])
        total_words += count
        print(f"  Lesson '{lesson_title}' -> id={lesson_id}, {count} words")

    print(f"Done. Seeded {total_words} words across {len(grouped)} lessons.")


if __name__ == "__main__":
    main()