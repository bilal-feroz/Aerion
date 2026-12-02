"""How the model is checked, and how its Yes/No cut-off is chosen.

Two rules run through everything here. A score only counts if it comes from aircraft the model never saw, because
the weekly records of one aircraft resemble each other. And the cut-off is the one that does best on average over
many resampled fleets, so that it does not chase one lucky split.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .features import GROUP
from .models import Blend


def aircraft_folds(groups, k: int = 5, seed: int = 0):
    """Whole aircraft go to one side or the other."""
    names = np.array(sorted(set(groups)))
    np.random.default_rng(seed).shuffle(names)
    for part in np.array_split(names, k):
        held_out = np.isin(groups, part)
        yield ~held_out, held_out


def out_of_fold(X, y, groups, repeats: int = 4, make=Blend):
    """Every row scored by a model that never saw its aircraft. One array of scores per repeat."""
    scores = np.zeros((repeats, len(y)))
    for r in range(repeats):
        for train, held_out in aircraft_folds(groups, seed=r):
            scores[r, held_out] = make().fit(X[train], y[train]).predict_proba(X[held_out])
    return scores


def confusion(y, flagged) -> dict:
    tp = int((flagged & (y == 1)).sum())
    fp = int((flagged & (y == 0)).sum())
    fn = int((~flagged & (y == 1)).sum())
    tn = int((~flagged & (y == 0)).sum())
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": tp / max(tp + fp, 1), "recall": tp / max(tp + fn, 1),
            "f1": 2 * tp / max(2 * tp + fp + fn, 1), "accuracy": (tp + tn) / max(len(y), 1)}


def choose_threshold(y, scores, groups, n_boot: int = 300, seed: int = 0, weights=None):
    """The cut-off with the best average F1 over many resampled fleets.
    Optional row weights make the resampled fleets resemble another population."""
    grid = np.round(np.arange(0.15, 0.61, 0.01), 2)
    rng = np.random.default_rng(seed)
    names = np.unique(groups)
    rows_of = {a: np.where(groups == a)[0] for a in names}
    w = np.ones(len(y)) if weights is None else np.asarray(weights, float)
    total = np.zeros(len(grid))
    for _ in range(n_boot):
        rows = np.concatenate([rows_of[a] for a in rng.choice(names, len(names))])
        s, yy, ww = scores[rng.integers(len(scores))][rows], y[rows], w[rows]
        positives = ww[yy == 1].sum()
        for j, cut in enumerate(grid):
            flagged = s >= cut
            total[j] += 2 * ww[flagged & (yy == 1)].sum() / max(ww[flagged].sum() + positives, 1e-9)
    curve = total / n_boot
    return float(grid[int(np.argmax(curve))]), dict(zip(grid.tolist(), curve.round(4).tolist()))


def replacement_rows(history: pd.DataFrame, fleet: pd.DataFrame):
    """Which rows of the history resemble the fleet the model will work on, and how to weight them.

    Every aircraft in the history starts on a unit that was already part-worn when its records begin. A fleet
    under review has been flying for longer, so most of its aircraft are on a replacement that was fitted new. So
    the cut-off is judged on replacement units, weighted to that fleet's mix of fluid grades. IDs and dates decide
    only which rows are used for this check; they are never inputs to the model."""
    dates = pd.to_datetime(history["Observation_Date"])
    first_unit = history.loc[dates.groupby(history[GROUP]).idxmin()].set_index(GROUP)["Actuator_ID"]
    like = ~history["Actuator_ID"].eq(history[GROUP].map(first_unit)).to_numpy()
    fleet_mix = fleet["Hydraulic_Fluid_Grade"].value_counts(normalize=True)
    history_mix = history.loc[like, "Hydraulic_Fluid_Grade"].value_counts(normalize=True)
    weights = history["Hydraulic_Fluid_Grade"].map(fleet_mix / history_mix).fillna(1.0).to_numpy(float)
    return like, weights


def pick_cutoff(y, scores, groups, like, weights, n_boot: int = 300):
    """The best cut-off on the rows that resemble the fleet under review. Cut-offs within 0.001 of that best count as
    tied, and the tie goes to the one that scores best on all rows. Returns the cut-off, the all-rows best, and
    both F1 curves."""
    all_best, all_curve = choose_threshold(y, scores, groups, n_boot=n_boot)
    _, like_curve = choose_threshold(y[like], scores[:, like], groups[like], n_boot=n_boot, weights=weights[like])
    top = max(like_curve.values())
    tied = [cut for cut, f1 in like_curve.items() if f1 >= top - 0.001]
    return max(tied, key=lambda cut: all_curve[cut]), all_best, all_curve, like_curve
