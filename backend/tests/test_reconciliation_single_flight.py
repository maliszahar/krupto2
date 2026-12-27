"""DIAG-001e regression: concurrent reconciliations must run one at a time.

Field fatal dumps (27.12): three native crashes with several threads inside
`_run_reconciliation -> prediction_log.status -> _read_records` at once. Each
run re-reads the whole journal (~1.1 GB peak at 620k records), so parallel runs
multiplied memory use.
"""

import threading
import time

from backend.app import main


def test_concurrent_reconciliations_run_one_at_a_time(monkeypatch):
    lock = threading.Lock()
    state = {"active": 0, "max_active": 0, "runs": 0}

    def fake_unlocked():
        with lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
            state["runs"] += 1
        time.sleep(0.2)
        with lock:
            state["active"] -= 1
        return {"ok": True}

    monkeypatch.setattr(main, "_run_reconciliation_unlocked", fake_unlocked)
    threads = [threading.Thread(target=main._run_reconciliation) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert state["runs"] == 4
    assert state["max_active"] == 1, f"reconciliations overlapped: max {state['max_active']}"
