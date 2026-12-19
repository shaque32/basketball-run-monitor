"""Chronological, game-atomic splits and out-of-fold prediction."""
from __future__ import annotations

import datetime as dt
import re

import numpy as np

_MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_TICKER_RE = re.compile(r"^[A-Z0-9]+-(\d{2})([A-Z]{3})(\d{2})")


def game_date(event_ticker: str) -> dt.date:
    """Scheduled US game date from e.g. 'KXNBAGAME-26DEC19PORCHA' (YY MON DD) -> 2026-12-19."""
    m = _TICKER_RE.match(event_ticker.strip().upper())
    if not m or m.group(2) not in _MONTHS:
        raise ValueError(f"cannot parse game date from {event_ticker!r}")
    return dt.date(2000 + int(m.group(1)), _MONTHS[m.group(2)], int(m.group(3)))


def _dates(dates):
    return np.array(list(dates), dtype=object)


def assert_no_overlap(train_game_ids, test_game_ids) -> None:
    """Raise AssertionError if any game id is in both train and test."""
    both = set(train_game_ids) & set(test_game_ids)
    if both:
        raise AssertionError(f"{len(both)} games straddle train/test, e.g. {sorted(both)[:3]}")


def assert_chronological(train_dates, test_dates) -> None:
    """Raise AssertionError unless every train date is strictly earlier than every test date."""
    tr, te = list(train_dates), list(test_dates)
    if tr and te and not max(tr) < min(te):
        raise AssertionError(f"train max {max(tr)} is not before test min {min(te)}")


def expanding_date_folds(dates, boundaries, game_ids=None):
    """Expanding-window folds. Fold i: train date < boundaries[i], test boundaries[i] <= date < boundaries[i+1]
    (last fold is open-ended). Returns list of (train_mask, test_mask) boolean arrays.

    If game_ids is given, every row of a game takes that game's earliest date, so a game can never be
    split across folds; the property is asserted. Empty folds are still returned (callers may skip them).
    """
    d = _dates(dates)
    b = list(boundaries)
    if any(b[i] >= b[i + 1] for i in range(len(b) - 1)):
        raise ValueError("boundaries must be strictly increasing")
    if game_ids is not None:
        gid = np.asarray(list(game_ids), dtype=object)
        if len(gid) != len(d):
            raise ValueError("length mismatch")
        first = {}
        for g, x in zip(gid, d):
            if g not in first or x < first[g]:
                first[g] = x
        d = np.array([first[g] for g in gid], dtype=object)
    folds = []
    for i, lo in enumerate(b):
        hi = b[i + 1] if i + 1 < len(b) else None
        train = np.array([x < lo for x in d], dtype=bool)
        test = np.array([x >= lo and (hi is None or x < hi) for x in d], dtype=bool)
        if game_ids is not None:
            assert_no_overlap(gid[train], gid[test])
        assert_chronological(d[train], d[test])
        folds.append((train, test))
    return folds


def sealed_split(dates, seal_start: dt.date):
    """(dev_mask, sealed_mask): dev = date < seal_start, sealed = date >= seal_start."""
    d = _dates(dates)
    sealed = np.array([x >= seal_start for x in d], dtype=bool)
    return ~sealed, sealed


def _take(X, mask):
    if hasattr(X, "iloc"):
        return X.iloc[np.flatnonzero(mask)]
    return np.asarray(X)[mask]


def oof_predictions(fit_fn, predict_fn, X, y, dates, game_ids, boundaries):
    """Chronological out-of-fold predictions.

    For fold i: model = fit_fn(X_train, y_train) using rows with date < boundaries[i] only, then
    predict_fn(model, X_test) fills rows in [boundaries[i], boundaries[i+1]). Rows before the first
    boundary stay NaN, as do folds with no training rows. Returns a float array of len(dates).
    """
    d = _dates(dates)
    yy = np.asarray(y)
    out = np.full(len(d), np.nan)
    for train, test in expanding_date_folds(d, boundaries, game_ids):
        if not train.any() or not test.any():
            continue
        model = fit_fn(_take(X, train), yy[train])
        out[test] = np.asarray(predict_fn(model, _take(X, test)), dtype=float)
    return out
