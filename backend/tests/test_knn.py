"""AI3 (0.1.110): stdlib k-NN direction model used by the arena."""
from backend.app.features import FEATURE_NAMES
from backend.app.knn import predict_proba, train_knn


def _feats(up: bool) -> dict:
    base = {name: 0.0 for name in FEATURE_NAMES}
    base["ret_5"] = 1.0 if up else -1.0
    return base


def test_knn_separates_opposite_clusters():
    rows = [(_feats(True), 1)] * 20 + [(_feats(False), -1)] * 20
    model = train_knn(rows)
    assert predict_proba(model, _feats(True)) == 1.0
    assert predict_proba(model, _feats(False)) == 0.0


def test_knn_mixed_neighbourhood_gives_share_probability():
    rows = [(_feats(True), 1)] * 10 + [(_feats(False), -1)] * 10
    model = train_knn(rows, k=20)
    prob = predict_proba(model, _feats(True))
    assert prob is not None
    assert 0.4 <= prob <= 0.6  # k охоплює обидва кластери порівну


def test_knn_single_class_and_unusable_contract():
    up_only = train_knn([(_feats(True), 1)] * 5)
    assert predict_proba(up_only, _feats(False)) == 1.0
    empty = train_knn([])
    assert predict_proba(empty, _feats(True)) == 1.0  # constant UP, як в інших моделей
    model = train_knn([(_feats(True), 1)] * 5 + [(_feats(False), -1)] * 5)
    broken = {name: None for name in FEATURE_NAMES}
    assert predict_proba(model, broken) is None


def test_knn_deterministic_same_rows_same_probability():
    rows = [(_feats(i % 2 == 0), 1 if i % 2 == 0 else -1) for i in range(60)]
    first = train_knn(rows)
    second = train_knn(rows)
    assert predict_proba(first, _feats(True)) == predict_proba(second, _feats(True))
