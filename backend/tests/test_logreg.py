"""ML-001 start: tiny deterministic logistic regression (pure stdlib)."""
from backend.app.features import FEATURE_NAMES
from backend.app.logreg import predict, predict_proba, train_logistic


def _row(up: bool, strength: float = 1.0) -> dict:
    """Separable row: ret_1 positive for UP, negative for DOWN."""
    base = {name: 0.0 for name in FEATURE_NAMES}
    base["ret_1"] = (0.02 * strength) if up else (-0.02 * strength)
    base["rsi_14"] = 60.0 if up else 40.0
    return base


def _training_set():
    rows = []
    for i in range(60):
        s = 0.5 + (i % 7) * 0.25
        rows.append((_row(True, s), 1))
        rows.append((_row(False, s), -1))
    return rows


def test_learns_separable_direction():
    model = train_logistic(_training_set())
    assert predict(model, _row(True, 1.2)) == 1
    assert predict(model, _row(False, 1.2)) == -1
    prob_up = predict_proba(model, _row(True, 1.2))
    prob_down = predict_proba(model, _row(False, 1.2))
    assert prob_up is not None and prob_up > 0.75
    assert prob_down is not None and prob_down < 0.25


def test_training_is_deterministic():
    first = train_logistic(_training_set())
    second = train_logistic(_training_set())
    assert first.weights == second.weights
    assert first.bias == second.bias


def test_missing_feature_is_unknown_not_imputed():
    model = train_logistic(_training_set())
    row = _row(True)
    row["ema_gap_12_26"] = None
    assert predict(model, row) is None
    assert predict_proba(model, row) is None


def test_single_class_training_becomes_constant():
    model = train_logistic([(_row(True), 1)] * 30)
    assert predict(model, _row(False)) == 1
    assert predict_proba(model, _row(False)) == 1.0
