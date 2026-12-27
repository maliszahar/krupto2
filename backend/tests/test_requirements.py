from pathlib import Path

import pytest

from scripts.check_requirements import parse_matrix, render_summary

ROOT = Path(__file__).resolve().parents[2]


def test_requirements_matrix_has_unique_valid_ids_and_generated_summary():
    text = (ROOT / "REQUIREMENTS_MATRIX.md").read_text(encoding="utf-8")
    rows = parse_matrix(text)
    summary = render_summary(rows)
    assert len(rows) >= 90
    verified_ids = {requirement_id for requirement_id, status, _ in rows if status == "VERIFIED"}
    assert verified_ids == {"SYS-002", "SYS-006"}, "Update this allowlist only with checked-in target-platform evidence."
    evidence = ROOT / "docs/testing/evidence/WINDOWS_ACCEPTANCE_2026-12-22.md"
    assert evidence.is_file()
    assert "a32f8c942682363c13a6b23b0c19b63f0eb17a141ebbc6c30e057bcde4e34e97" in evidence.read_text(encoding="utf-8")
    start = text.index("<!-- generated-requirements-summary:start -->")
    end = text.index("<!-- generated-requirements-summary:end -->")
    actual = text[start + len("<!-- generated-requirements-summary:start -->"):end].strip()
    assert actual == summary


def test_requirements_matrix_checker_rejects_duplicate_ids_and_unknown_statuses():
    duplicate = "| AA-001 | P0 | example | IMPLEMENTED | evidence |\n| AA-001 | P0 | example | TESTED | evidence |"
    with pytest.raises(ValueError, match="повторюється"):
        parse_matrix(duplicate)
    unknown = "| AA-001 | P0 | example | MAYBE | evidence |"
    with pytest.raises(ValueError, match="невідомий статус"):
        parse_matrix(unknown)


def test_ui_no_longer_contains_static_market_sparkline():
    source = (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    assert "mini-spark" not in source
    assert "[10,15,9,18,12,21,15,24,17,27]" not in source


def test_windows_batch_files_use_crlf_and_repository_enforces_it():
    batch_files = [*ROOT.glob("*.bat"), *(ROOT / "scripts").glob("*.bat")]
    assert batch_files
    for path in batch_files:
        content = path.read_bytes()
        crlf = bytes((13, 10))
        lf = bytes((10,))
        assert crlf in content, f"{path.relative_to(ROOT)} must contain CRLF line endings"
        assert content.replace(crlf, b"").find(lf) == -1, f"{path.relative_to(ROOT)} contains bare LF"
    attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.bat text eol=crlf" in attributes
    start_script = (ROOT / "scripts/START.bat").read_text(encoding="utf-8")
    assert "call npm run dev" in start_script
    assert "pause >nul" in start_script
    assert "exit /b %APP_EXIT_CODE%" in start_script


def test_requirements_matrix_checker_rejects_extra_columns():
    # RA-15 (0.2.51): рядок із 6 комірками (порожня перед доказом) ламає
    # markdown-таблицю й маскує доказ — валідатор вимагає рівно 5 колонок.
    six_cells = "| AA-001 | P0 | example | TESTED | | evidence |"
    with pytest.raises(ValueError, match="рівно 5"):
        parse_matrix(six_cells)
    four_cells = "| AA-001 | P0 | example | TESTED |"
    with pytest.raises(ValueError, match="рівно 5"):
        parse_matrix(four_cells)
