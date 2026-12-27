from pathlib import Path
import re

import pytest

import scripts.package_zip as package_zip


@pytest.mark.parametrize("filename", [
    "wallet.db",
    "wallet.db-wal",
    "wallet.db-shm",
    "wallet.db-journal",
    "wallet.sqlite",
    "wallet.sqlite-wal",
    "wallet.sqlite-shm",
    "wallet.sqlite-journal",
    "wallet.sqlite3",
    "wallet.sqlite3-wal",
    "wallet.sqlite3-shm",
    "wallet.sqlite3-journal",
    "WALLET.SQLITE3-WAL",
])
def test_source_zip_excludes_sqlite_database_and_sidecar_files(tmp_path, monkeypatch, filename):
    monkeypatch.setattr(package_zip, "ROOT", tmp_path)
    source = tmp_path / filename
    source.write_text("do not package", encoding="utf-8")
    assert package_zip.should_include(source) is False


def test_source_zip_keeps_regular_source_and_docs(tmp_path, monkeypatch):
    monkeypatch.setattr(package_zip, "ROOT", tmp_path)
    source = tmp_path / "README.md"
    source.write_text("safe source", encoding="utf-8")
    assert package_zip.should_include(source) is True


def test_source_zip_excludes_environment_files(tmp_path, monkeypatch):
    monkeypatch.setattr(package_zip, "ROOT", tmp_path)
    secret = tmp_path / ".env"
    secret.write_text("SECRET=value", encoding="utf-8")
    assert package_zip.should_include(secret) is False


def test_gitignore_covers_database_sidecars_and_environment_files():
    patterns = (Path(package_zip.ROOT) / ".gitignore").read_text(encoding="utf-8")
    for pattern in (".env", ".env.*", "*.db-wal", "*.sqlite-wal", "*.sqlite3-wal", "*.sqlite3-shm"):
        assert pattern in patterns


def test_windows_acceptance_script_is_windows_powershell_5_1_safe():
    script = (Path(package_zip.ROOT) / "scripts" / "WINDOWS_ACCEPTANCE.ps1").read_bytes()
    assert script.startswith(b"\xef\xbb\xbf")
    text = script.decode("utf-8-sig")
    assert not any(character in text for character in "‘’“”")
    parameter_block = re.split(r"\r?\n\)\r?\n", text, maxsplit=1)[0]
    assert "[string]$AppRoot = ''" in parameter_block
    assert "$PSScriptRoot" not in parameter_block


def test_runtime_lock_does_not_install_uvloop_on_windows():
    requirements = (Path(package_zip.ROOT) / "backend" / "requirements.txt").read_text(encoding="utf-8")
    lock = (Path(package_zip.ROOT) / "backend" / "requirements-lock.txt").read_text(encoding="utf-8")
    assert "uvicorn[standard]" not in requirements
    assert "uvloop==" not in lock


def test_windows_acceptance_launcher_runs_setup_and_passes_absolute_app_root():
    launcher = (Path(package_zip.ROOT) / "RUN_WINDOWS_ACCEPTANCE.bat").read_text(encoding="utf-8")
    assert 'call "%~dp0SETUP.bat"' in launcher
    assert '-AppRoot "%~dp0."' in launcher
    assert "WINDOWS_ACCEPTANCE.ps1" in launcher
    assert "Expected 0.1.14; found" in launcher
    assert launcher.index("source version") < launcher.index('call "%~dp0SETUP.bat"')


def test_windows_acceptance_uses_fresh_uvicorn_startup_pid_for_backend_count():
    script = (Path(package_zip.ROOT) / "scripts" / "WINDOWS_ACCEPTANCE.ps1").read_bytes().decode("utf-8-sig")
    assert "Get-LoggedUvicornChildren" in script
    assert "Started server process\\s+\\[(\\d+)\\]" in script
    assert "$BackendLogStartOffset = [long](Get-Item -LiteralPath $BackendLogPath).Length" in script
    assert "Secondary Main process rejected by single-instance lock; exiting." in script


def test_windows_acceptance_crash_probe_targets_only_verified_owned_backend():
    script = (Path(package_zip.ROOT) / "scripts" / "WINDOWS_ACCEPTANCE.ps1").read_bytes().decode("utf-8-sig")
    assert "Get-LoggedUvicornChildren" in script
    assert "[System.IO.FileShare]::ReadWrite" in script
    assert "Start-Sleep -Milliseconds 100" in script
    assert "CreationDate.ToString('o') -eq [string]$crashTarget.creationDate" in script
    assert "$targetProcess.StartTime.ToUniversalTime()" in script
    assert "Process]::GetProcessById([int]$crashTarget.processId)" in script
    assert "$targetProcess.Kill()" in script
    assert "Backend recovered and passed authenticated readiness." in script
    assert "never targets unknown PIDs or legacy port 8765" in script
