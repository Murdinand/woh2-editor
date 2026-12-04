import pytest

from woh2editor.landmark_fit import Landmark, fit

CPP, OX, OY = 577.5, 932.0, 876.0  # New Laurentia values as a known answer


def lm(x, y, noise=(0.0, 0.0)):
    return Landmark(x, y, x / CPP + OX + noise[0], y / CPP + OY + noise[1])


def test_two_landmarks_recover_exact_calibration():
    f = fit([lm(-300000, -250000), lm(400000, 350000)])
    assert f.cm_per_px == pytest.approx(CPP)
    assert f.origin_px == pytest.approx((OX, OY))
    assert max(f.residuals_m) == pytest.approx(0, abs=1e-6)


def test_three_noisy_landmarks_close_and_residuals_reported():
    f = fit([lm(-300000, -250000, (2, -1)), lm(400000, 350000, (-1, 2)),
             lm(100000, -400000, (1, 1))])
    assert f.cm_per_px == pytest.approx(CPP, rel=0.01)
    assert all(r < 25 for r in f.residuals_m)  # metres; 2 px at 5.8 m/px


def test_needs_two_distinct_landmarks():
    with pytest.raises(ValueError):
        fit([lm(0, 0)])
    with pytest.raises(ValueError):
        fit([lm(1000, 1000), lm(1000, 1000)])


def test_flipped_pairing_is_rejected():
    a, b = lm(-300000, -250000), lm(400000, 350000)
    a.px, b.px, a.py, b.py = b.px, a.px, b.py, a.py
    with pytest.raises(ValueError):
        fit([a, b])
