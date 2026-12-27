"""ML-001 (0.2.61): gradient-boosted direction model (boosting-stdlib-v1).

Contract mirrors logreg/forest: deterministic (no RNG — same rows in,
same probabilities out), honest abstention on unusable features, and
degenerate training sets degrade to a constant majority model.
"""
import math

from backend.app.boosting import (
    MODEL_VERSION, predict, predict_proba, train_boosting,
)
from backend.app.features import FEATURE_NAMES


def _row(signal, label, noise=0.0):
    feats = {name: 0.0 for name in FEATURE_NAMES}
    feats["ret_1"] = signal + noise
    return (feats, label)


def _signal_rows(total=400):
    rows = []
    for i in range(total):
        signal = 1.0 if i % 2 == 0 else -1.0
        rows.append(_row(signal, 1 if signal > 0 else -1, noise=((i * 37) % 11 - 5) / 50.0))
    return rows


def test_model_version_exported():
    assert MODEL_VERSION == "boosting-stdlib-v1"


def test_learns_separable_signal():
    model = train_boosting(_signal_rows())
    assert model.constant is None
    assert predict_proba(model, _row(1.0, 1)[0]) > 0.75
    assert predict_proba(model, _row(-1.0, -1)[0]) < 0.25
    assert predict(model, _row(1.0, 1)[0]) == 1
    assert predict(model, _row(-1.0, -1)[0]) == -1


def test_training_is_deterministic():
    rows = _signal_rows(200)
    first = train_boosting(rows)
    second = train_boosting(rows)
    probe = _row(0.5, 1)[0]
    assert predict_proba(first, probe) == predict_proba(second, probe)


def test_beats_prior_log_loss_on_signal():
    rows = _signal_rows()
    model = train_boosting(rows)
    prior = sum(1 for _f, y in rows if y > 0) / len(rows)
    def log_loss(probs):
        total = 0.0
        for prob, (_f, y) in zip(probs, rows):
            p = min(max(prob, 1e-15), 1.0 - 1e-15)
            total += -(math.log(p) if y > 0 else math.log(1.0 - p))
        return total / len(rows)
    boosted = log_loss([predict_proba(model, f) for f, _y in rows])
    naive = log_loss([prior] * len(rows))
    assert boosted < naive


def test_missing_feature_is_unpredicted():
    model = train_boosting(_signal_rows(100))
    broken = _row(1.0, 1)[0]
    broken["ret_1"] = None
    assert predict_proba(model, broken) is None
    assert predict(model, broken) is None


def test_degenerate_training_sets_degrade_to_constant():
    assert predict_proba(train_boosting([]), _row(0.0, 1)[0]) == 1.0
    only_up = [_row(1.0, 1)] * 100
    assert predict_proba(train_boosting(only_up), _row(-1.0, 1)[0]) == 1.0
    only_down = [_row(-1.0, -1)] * 100
    assert predict_proba(train_boosting(only_down), _row(1.0, -1)[0]) == 0.0
    tiny = [_row(1.0, 1)] * 3 + [_row(-1.0, -1)]
    tiny_model = train_boosting(tiny)
    assert tiny_model.constant == 1  # majority of a <40-row set
    assert predict_proba(tiny_model, _row(-1.0, -1)[0]) == 1.0


def test_no_signal_keeps_prior():
    # Every feature identical -> no split exists -> bare prior, honestly.
    rows = [({name: 0.25 for name in FEATURE_NAMES}, 1 if i % 2 else -1) for i in range(200)]
    model = train_boosting(rows)
    assert model.constant is None
    assert model.trees == ()
    prob = predict_proba(model, rows[0][0])
    assert prob is not None and abs(prob - 0.5) < 1e-9
