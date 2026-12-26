#!/usr/bin/env python3
"""Validate the Markdown requirements matrix and its generated status totals."""
from __future__ import annotations

import argparse
import collections
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "REQUIREMENTS_MATRIX.md"
VALID_STATUSES = {"NOT_STARTED", "IN_PROGRESS", "IMPLEMENTED", "TESTED", "VERIFIED", "BLOCKED", "DEFERRED"}
ROW_PATTERN = re.compile(r"^\|\s*([A-Z][A-Z0-9_]*-\d+)\s*\|")
MARKER_START = "<!-- generated-requirements-summary:start -->"
MARKER_END = "<!-- generated-requirements-summary:end -->"


def parse_matrix(text: str) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not ROW_PATTERN.match(line):
            continue
        columns = [column.strip() for column in line.strip().strip("|").split("|")]
        if len(columns) != 5:
            # RA-15 (0.2.51): зайва порожня комірка ламає markdown-таблицю
            # і маскує доказ від валідатора — рівно 5 колонок заголовка.
            raise ValueError(
                f"Рядок {line_number}: очікується рівно 5 колонок таблиці, знайдено {len(columns)}.")
        requirement_id, status, evidence = columns[0], columns[3], columns[4]
        if requirement_id in seen:
            raise ValueError(f"Рядок {line_number}: ID {requirement_id} повторюється.")
        seen.add(requirement_id)
        if status not in VALID_STATUSES:
            raise ValueError(f"Рядок {line_number}: невідомий статус {status!r}.")
        if status == "VERIFIED" and evidence in {"", "—", "-"}:
            raise ValueError(f"Рядок {line_number}: VERIFIED вимагає посилання на доказ.")
        rows.append((requirement_id, status, evidence))
    if not rows:
        raise ValueError("У матриці не знайдено жодної вимоги.")
    return rows


def render_summary(rows: list[tuple[str, str, str]]) -> str:
    counts = collections.Counter(status for _, status, _ in rows)
    order = ("IMPLEMENTED", "TESTED", "IN_PROGRESS", "NOT_STARTED", "DEFERRED", "BLOCKED", "VERIFIED")
    details = "; ".join(f"{status} {counts[status]}" for status in order)
    return f"**Згенеровано перевіркою:** {len(rows)} унікальних ID. {details}."


def update_summary(text: str, summary: str) -> str:
    start = text.find(MARKER_START)
    end = text.find(MARKER_END)
    if start < 0 or end < 0 or end < start:
        raise ValueError("У матриці немає коректних маркерів згенерованого підсумку.")
    start_content = start + len(MARKER_START)
    return text[:start_content] + "\n" + summary + "\n" + text[end:]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--update", action="store_true", help="перегенерувати підсумок статусів у матриці")
    args = parser.parse_args()
    text = MATRIX.read_text(encoding="utf-8")
    try:
        rows = parse_matrix(text)
        expected = render_summary(rows)
        if args.update:
            MATRIX.write_text(update_summary(text, expected), encoding="utf-8")
            text = MATRIX.read_text(encoding="utf-8")
        start = text.find(MARKER_START)
        end = text.find(MARKER_END)
        actual = text[start + len(MARKER_START):end].strip() if start >= 0 and end >= 0 else ""
        if actual != expected:
            raise ValueError("Підсумок статусів не відповідає рядкам. Запустіть python3 scripts/check_requirements.py --update")
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"OK: {expected}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
