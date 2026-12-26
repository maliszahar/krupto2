"""Build a versioned source ZIP for Windows users (no compiled installer)."""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "Crypto AI Scalper Pro 2 Z"
EXCLUDED_DIRS = {
    ".arena", ".git", ".local", ".mypy_cache", ".next", ".pytest_cache",
    ".ruff_cache", ".venv", ".vite", "__pycache__", "coverage", "data", "dist",
    "node_modules", "out", "release", "artifacts", "target",
}
# "data" (0.2.30): папка даних програми біля неї — не частина дистрибутива.
EXCLUDED_FILES = {"AUDIT_REPORT.md", "data-folder.txt", "session.token"}
EXCLUDED_SUFFIXES = {".log", ".pyc", ".pyo", ".zip"}
DATABASE_ARTIFACT_RE = re.compile(r"\.(?:db|sqlite3?)(?:-(?:wal|shm|journal))?$", re.IGNORECASE)


def should_include(path: Path) -> bool:
    relative = path.relative_to(ROOT)
    if any(part in EXCLUDED_DIRS for part in relative.parts):
        return False
    if path.is_symlink() or path.name in EXCLUDED_FILES or path.suffix.lower() in EXCLUDED_SUFFIXES:
        return False
    if DATABASE_ARTIFACT_RE.search(path.name):
        return False
    if path.name == ".env" or path.name.startswith(".env."):
        return False
    return path.is_file()


def main() -> Path:
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    version = package.get("version")
    if not isinstance(version, str) or not version:
        raise ValueError("У package.json не задано версію програми.")

    release_dir = ROOT / "release"
    release_dir.mkdir(exist_ok=True)
    archive = release_dir / f"{APP_NAME} v{version}.zip"
    archive_root = APP_NAME

    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for path in sorted(ROOT.rglob("*")):
            if should_include(path):
                relative = path.relative_to(ROOT).as_posix()
                bundle.write(path, f"{archive_root}/{relative}")
        bundle.writestr(f"{archive_root}/VERSION.txt", f"{APP_NAME}\nВерсія {version}\n")

    return archive


if __name__ == "__main__":
    print(main())
