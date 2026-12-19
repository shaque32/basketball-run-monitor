import datetime as dt

import numpy as np
import pytest

from runmon.eval import splits as s

D = dt.date


def test_game_date():
    assert s.game_date("KXNBAGAME-26DEC19PORCHA") == D(2026, 12, 19)
    assert s.game_date("KXNBAGAME-27JAN05LALBOS") == D(2027, 1, 5)
    with pytest.raises(ValueError):
        s.game_date("garbage")


def test_folds_and_atomic_games():
    dates = [D(2026, 12, d) for d in (1, 1, 2, 3, 4, 5, 6)]
    gids = ["a", "a", "b", "c", "d", "e", "f"]
    folds = s.expanding_date_folds(dates, [D(2026, 12, 3), D(2026, 12, 5)], gids)
    (tr0, te0), (tr1, te1) = folds
    assert tr0.sum() == 3 and te0.sum() == 2 and tr1.sum() == 5 and te1.sum() == 2
    assert not (tr0 & te0).any()


def test_game_straddling_midnight_stays_atomic():
    dates = [D(2026, 12, 2), D(2026, 12, 3)]  # same game, rows with different dates
    tr, te = s.expanding_date_folds(dates, [D(2026, 12, 3)], ["g", "g"])[0]
    assert not (tr & te).any()
    # game assigned to its earliest date -> both rows in the same side (here neither: date 12-02 < boundary => train)
    assert tr.tolist() == [True, True] and te.tolist() == [False, False]


def test_asserts():
    s.assert_no_overlap(["a"], ["b"])
    with pytest.raises(AssertionError):
        s.assert_no_overlap(["a", "b"], ["b"])
    s.assert_chronological([D(2026, 1, 1)], [D(2026, 1, 2)])
    with pytest.raises(AssertionError):
        s.assert_chronological([D(2026, 1, 2)], [D(2026, 1, 2)])
    with pytest.raises(ValueError):
        s.expanding_date_folds([D(2026, 1, 1)], [D(2026, 2, 1), D(2026, 1, 1)])


def test_sealed():
    dates = [D(2026, 1, 1), D(2026, 3, 1), D(2026, 3, 2)]
    dev, sealed = s.sealed_split(dates, D(2026, 3, 1))
    assert dev.tolist() == [True, False, False] and sealed.tolist() == [False, True, True]


def test_oof_never_sees_future():
    n = 12
    dates = [D(2026, 12, 1 + i // 2) for i in range(n)]
    gids = [f"g{i}" for i in range(n)]
    X = np.arange(n, dtype=float).reshape(-1, 1)
    y = np.arange(n, dtype=float)
    seen = []

    def fit(Xt, yt):
        seen.append(Xt.max())
        return float(yt.mean())

    def pred(model, Xt):
        return np.full(len(Xt), model)

    bounds = [D(2026, 12, 3), D(2026, 12, 5)]
    out = s.oof_predictions(fit, pred, X, y, dates, gids, bounds)
    assert np.isnan(out[:4]).all() and not np.isnan(out[4:]).any()
    # fold 0 trains on rows 0..3 (dates < 12-03), fold 1 on rows 0..7
    assert seen == [3.0, 7.0]
    assert out[4] == pytest.approx(1.5) and out[8] == pytest.approx(3.5)
    for mx, b in zip(seen, bounds):
        assert dates[int(mx)] < b
