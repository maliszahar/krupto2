"""CAL-001 completion (0.2.11): Platt calibration correction, honestly split.

The correction must (a) shrink overconfident probabilities toward the
observed base rate, (b) stay near the identity on already-calibrated
data, and (c) refuse to invent numbers on degenerate input. The
split-half report is the only honest claim: fit on the first half,
judge on the second.
"""
from backend.app.calibration import (
    apply_isotonic, apply_platt, calibration_correction, fit_isotonic,
    fit_platt, probability_metrics,
)


def _overconfident_rows(total=200, up_every=5):
    """Model says 90% up, reality rises only (up_every-1)/up_every of the time."""
    rows = []
    for i in range(total):
        actual = 0 if (i + 1) % up_every == 0 else 1  # 80% up at p=0.9
        rows.append((0.9, actual))
    return rows


def _calibrated_rows():
    """Deterministic perfectly-calibrated stream: p=0.3 rises 30% of the time…"""
    rows = []
    for prob, ups in ((0.3, 30), (0.5, 50), (0.7, 70), (0.9, 90)):
        rows.extend([(prob, 1)] * ups)
        rows.extend([(prob, 0)] * (100 - ups))
    # interleave so chronological halves both see every probability level
    return [rows[i] for i in range(0, len(rows), 2)] + \
           [rows[i] for i in range(1, len(rows), 2)]


def test_platt_shrinks_overconfident_probabilities():
    pairs = _overconfident_rows()
    params = fit_platt(pairs)
    assert params is not None
    a, b = params
    assert a < 1.0  # shrink toward the middle
    corrected = apply_platt(params, 0.9)
    assert 0.75 < corrected < 0.88  # toward the observed 80% rate, below raw 0.9


def test_platt_stays_near_identity_on_calibrated_data():
    params = fit_platt(_calibrated_rows())
    assert params is not None
    a, b = params
    assert 0.6 < a < 1.5
    assert abs(b) < 0.6
    assert abs(apply_platt(params, 0.9) - 0.9) < 0.12


def test_split_half_correction_improves_second_half_log_loss():
    report = calibration_correction(_overconfident_rows())
    assert report is not None
    assert report["fit_rows"] == 100 and report["eval_rows"] == 100
    assert report["eval_log_loss_calibrated"] < report["eval_log_loss_raw"]
    assert report["eval_brier_calibrated"] < report["eval_brier_raw"]
    assert report["eval_ece_calibrated"] < report["eval_ece_raw"]


def test_degenerate_inputs_yield_none_not_inventions():
    assert fit_platt([]) is None
    assert fit_platt(_overconfident_rows(total=9)) is None
    assert fit_platt([(0.9, 1)] * 50) is None  # single class
    assert calibration_correction(_overconfident_rows(total=59)) is None
    assert calibration_correction([(0.9, 1)] * 100) is None  # single class overall


def test_constant_probability_still_fits_base_rate_shift():
    # p is always 0.5 (logit 0): the only learnable signal is the intercept.
    pairs = [(0.5, 1 if i % 5 else 0) for i in range(100)]  # 80% up
    params = fit_platt(pairs)
    assert params is not None
    assert apply_platt(params, 0.5) > 0.65


def test_identity_params_are_identity_and_fit_is_deterministic():
    for p in (0.05, 0.3, 0.5, 0.8, 0.99):
        assert abs(apply_platt((1.0, 0.0), p) - p) < 1e-9
    pairs = _overconfident_rows()
    assert fit_platt(pairs) == fit_platt(pairs)


def test_probability_metrics_empty_and_known():
    assert probability_metrics([]) == {"log_loss": None, "brier": None, "ece": None, "rows": 0}
    metrics = probability_metrics([(0.5, 1), (0.5, 0)])
    assert metrics["rows"] == 2
    assert metrics["brier"] == 0.25
    assert metrics["ece"] == 0.0  # said 50%, happened 50%


def test_extreme_probabilities_do_not_crash():
    pairs = [(1.0, 1), (0.0, 0), (1.0, 0), (0.0, 1)] * 30
    params = fit_platt(pairs)
    assert params is not None
    assert 0.0 < apply_platt(params, 1.0) < 1.0
    assert probability_metrics(pairs)["log_loss"] is not None


def test_isotonic_is_monotone_and_shrinks_overconfidence():
    blocks = fit_isotonic(_overconfident_rows())
    assert blocks is not None
    values = [value for _upper, value in blocks]
    assert values == sorted(values)  # non-decreasing by construction
    corrected = apply_isotonic(blocks, 0.9)
    assert 0.7 <= corrected <= 0.9  # reality was 80% up at p=0.9
    # step function: below the first block it clamps to that block's value
    assert apply_isotonic(blocks, 0.0) == values[0]


def test_isotonic_degenerate_inputs():
    assert fit_isotonic([(0.5, 1)] * 30) is None        # single class
    assert fit_isotonic([(0.5, i % 2) for i in range(5)]) is None  # too few
    assert fit_isotonic([]) is None


def test_correction_reports_isotonic_and_best_method():
    rows = _calibrated_rows()
    report = calibration_correction(rows)
    assert report is not None
    assert report["best_method"] in ("platt", "isotonic")
    assert report["eval_log_loss_isotonic"] is not None
    assert report["eval_brier_isotonic"] is not None
    assert report["eval_ece_isotonic"] is not None
    assert report["suggested_isotonic"] is None or report["suggested_isotonic"]
    # suggested blocks are monotone too
    suggested = report["suggested_isotonic"] or []
    sugg_values = [value for _u, value in suggested]
    assert sugg_values == sorted(sugg_values)
