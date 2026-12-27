"""Safe, read-only local diagnostic report. Never contacts authenticated exchange APIs."""
import importlib.metadata
import platform
import shutil
import subprocess
import sys

print("Crypto AI Scalper Pro  2 Z — локальна перевірка")
print(f"ОС середовища: {platform.platform()}")
print(f"Python: {sys.version.split()[0]}")
for name in ("fastapi", "uvicorn", "httpx", "psutil"):
    try: print(f"{name}: {importlib.metadata.version(name)}")
    except importlib.metadata.PackageNotFoundError: print(f"{name}: НЕ ВСТАНОВЛЕНО")
print(f"Node.js: {shutil.which('node') or 'не знайдено в PATH'}")
print(f"nvidia-smi: {shutil.which('nvidia-smi') or 'не знайдено — GPU тут не перевірено'}")
try:
    r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], capture_output=True, text=True, timeout=3, check=False)
    if r.returncode == 0: print(f"GPU: {r.stdout.strip()}")
except (OSError, subprocess.TimeoutExpired): pass
print("Binance: онлайн-перевірка доступна через кнопку «Оновити дані» після запуску застосунку.")
print("Реальна торгівля: не підтримується.")
