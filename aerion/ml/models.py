"""The failure model: a logistic regression and small gradient-boosted trees, averaged.

The classes here are what the saved bundle (aerion/artifacts/model_bundle.joblib) is made of, so the app needs
this module to load it. Everything a model learns, including how it fills in a missing reading, is learned in
`fit` from the training rows it is given and travels with the fitted object.
"""
from __future__ import annotations

import lightgbm as lgb
import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import PolynomialFeatures, StandardScaler

from .features import LINEAR, MEASURED, RISING, SIGNALS, TREE


class LogitPoly:
    """Logistic regression on the readings, their squares and pairwise products. Missing values get the
    training median plus a was-missing flag, all learned from the training rows only."""

    def __init__(self, C: float = 0.3):
        self.C = C

    def _matrix(self, X):
        signals = self.signal_scale.transform(self.signal_fill.transform(X[SIGNALS]))
        return np.hstack([self.fill.transform(X[LINEAR]), X[MEASURED].isna().to_numpy(float),
                          self.poly.transform(signals)[:, len(SIGNALS):]])

    def fit(self, X, y):
        self.fill = SimpleImputer(strategy="median").fit(X[LINEAR])
        self.signal_fill = SimpleImputer(strategy="median").fit(X[SIGNALS])
        self.signal_scale = StandardScaler().fit(self.signal_fill.transform(X[SIGNALS]))
        self.poly = PolynomialFeatures(2, include_bias=False).fit(np.zeros((1, len(SIGNALS))))
        A = self._matrix(X)
        self.scale = StandardScaler().fit(A)
        self.model = LogisticRegression(C=self.C, max_iter=5000).fit(self.scale.transform(A), y)
        return self

    def predict_proba(self, X):
        return self.model.predict_proba(self.scale.transform(self._matrix(X)))[:, 1]


class BoostedTrees:
    """Small gradient-boosted trees (LightGBM), constrained so risk cannot fall as a wear reading rises.
    Missing values are handled natively. Several seeds are averaged to steady the result."""

    def __init__(self, seeds=(0,)):
        self.seeds = seeds

    def fit(self, X, y):
        constraints = [1 if c in RISING else 0 for c in TREE]
        self.models = [lgb.LGBMClassifier(
            n_estimators=500, learning_rate=0.02, num_leaves=8, min_child_samples=40, subsample=0.8,
            subsample_freq=1, colsample_bytree=0.7, reg_lambda=5.0, monotone_constraints=constraints,
            verbose=-1, random_state=seed).fit(X[TREE], y) for seed in self.seeds]
        return self

    def predict_proba(self, X):
        return np.mean([m.predict_proba(X[TREE])[:, 1] for m in self.models], axis=0)


class Blend:
    """The model the app runs: a weighted average of the two above. The logistic part is smooth and carries most
    of the weight. On aircraft left out of training the two score almost the same on their own, and their average
    ranks the records better than either does alone. The training report gives the figures."""

    WEIGHTS = (0.75, 0.25)

    def __init__(self, seeds=(0,)):
        self.parts = [LogitPoly(), BoostedTrees(seeds)]

    def fit(self, X, y):
        for part in self.parts:
            part.fit(X, y)
        return self

    def predict_proba(self, X):
        return sum(w * part.predict_proba(X) for w, part in zip(self.WEIGHTS, self.parts))
