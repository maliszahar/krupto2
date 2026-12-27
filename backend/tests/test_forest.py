"""Stage 08 (ML-001 second family): deterministic stdlib random forest."""
from backend.app.features import FEATURE_NAMES
from backend.app.forest import predict, predict_proba, train_forest


def _row(signal: float, label: int) -> tuple[dict, int]:
    # Signal in every feature: with 3-of-11 features per split, a lone
    # informative feature would legitimately be missed by many trees.
    return {name: signal for name in FEATURE_NAMES}, label


def test_separable_signal_learned_and_deterministic():
    rows = [_row(1.0, 1)] * 60 + [_row(-1.0, -1)] * 60
    first = train_forest(rows)
    second = train_forest(rows)
    up = predict_proba(first, _row(1.0, 1)[0])
    down = predict_proba(first, _row(-1.0, -1)[0])
    assert up is not None and up > 0.8
    assert down is not None and down < 0.2
    assert predict_proba(second, _row(1.0, 1)[0]) == up  # same seed, same forest
    assert predict(first, _row(1.0, 1)[0]) == 1
    assert predict(first, _row(-1.0, -1)[0]) == -1


def test_missing_feature_abstains_like_logistic():
    rows = [_row(1.0, 1)] * 60 + [_row(-1.0, -1)] * 60
    model = train_forest(rows)
    broken = _row(1.0, 1)[0]
    broken["rsi_14"] = None
    assert predict_proba(model, broken) is None
    assert predict(model, broken) is None


def test_degenerate_training_sets_degrade_to_constant():
    only_up = train_forest([_row(0.0, 1)] * 100)
    assert predict_proba(only_up, _row(0.0, 1)[0]) == 1.0
    assert predict_proba(train_forest([]), _row(0.0, 1)[0]) == 1.0
    tiny = train_forest([_row(1.0, 1)] * 9 + [_row(-1.0, -1)] * 30)  # 39 < _MIN_TRAIN_ROWS
    assert predict_proba(tiny, _row(1.0, 1)[0]) == 0.0  # majority DOWN constant
