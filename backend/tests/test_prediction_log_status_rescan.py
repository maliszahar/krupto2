"""DIAG-001f (0.2.84): cold start after appends re-reads the whole journal.

Fatal/stall dumps of 27.12 (fatal-30776, stall-30776, fatal-7688, fatal-24292) show
`prediction_log.status` / `_read_records` running right after SESSION_START, while
the journal is still growing. Measured here on the real class: a warm store answers
status() incrementally (0 line parses), but a NEW store instance (a restarted
backend) after more appends parses the whole journal again. This test documents
that gap; the aim of the fix is a sidecar that stays valid across appends.
"""
import backend.app.prediction_log as pl
from backend.tests.test_prediction_log import _record


class _CountingJson:
    def __init__(self, real):
        self._real = real
        self.loads_calls = 0

    def loads(self, *args, **kwargs):
        self.loads_calls += 1
        return self._real.loads(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


def test_cold_start_after_appends_rescans_whole_journal(tmp_path, monkeypatch):
    first = pl.PredictionLogStore(tmp_path)
    first.append_many([_record(bar_index=i) for i in range(200)])
    first.status()
    first.append_many([_record(bar_index=500)])  # sidecar not yet re-persisted (2 s throttle)

    restarted = pl.PredictionLogStore(tmp_path)
    counter = _CountingJson(pl.json)
    monkeypatch.setattr(pl, "json", counter)
    result = restarted.status()
    monkeypatch.undo()

    assert result["count"] == 201
    # Current behaviour: the whole journal (201 lines) is parsed on cold start.
    assert counter.loads_calls >= 201
