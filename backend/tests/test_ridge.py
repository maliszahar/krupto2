"""AI4 (0.2.34): ridge regression for the expected forward move in percent."""
import pytest

from backend.app.features import FEATURE_NAMES
from backend.app.ridge import predict_return_pct, train_ridge


def _features(**overrides):
    features = {name: 0.0 for name in FEATURE_NAMES}
    features.update(overrides)
    return features


def test_ridge_learns_signed_percent_move():
    rows = []
    for i in range(60):
        ret_1 = (i - 30) / 100.0  # -0.30 .. +0.29 as a fraction
        rows.append((_features(ret_1=ret_1), 50.0 * ret_1))  # +1% past move -> +0.5%
    model = train_ridge(rows)
    assert model.constant is None
    predicted = predict_return_pct(model, _features(ret_1=0.04))
    assert predicted == pytest.approx(2.0, abs=0.35)


def test_ridge_abstains_on_missing_feature():
    model = train_ridge([(_features(ret_1=i / 100.0), float(i)) for i in range(30)])
    broken = _features(ret_1=0.01)
    broken["rsi_14"] = None
    assert predict_return_pct(model, broken) is None


def test_ridge_tiny_train_falls_back_to_mean_return():
    rows = [(_features(), 1.0), (_features(), 2.0), (_features(), 3.0)]
    model = train_ridge(rows)
    assert model.constant == 2.0
    assert predict_return_pct(model, _features()) == 2.0


def test_ridge_empty_train_predicts_zero():
    model = train_ridge([])
    assert predict_return_pct(model, _features()) == 0.0
