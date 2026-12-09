"""Gaussian-process surrogate of the PyBaMM "engineering" model (contact resistance assumed 0).

1. sweep():  run the physics model on a Latin-hypercube design over the structure space -> data/train_runs.parquet
2. fit():    fit one GP per output with an anisotropic (ARD) RBF kernel; hold out 20 % to report error
             -> data/surrogate.joblib, data/surrogate_metrics.json

Inputs (all three are features for every output; the GP learns which ones matter via length scales):
    loading_ratio 0.90-1.12, porosity 0.19-0.30, fc_c_rate 0.5-1.5
"""
from __future__ import annotations

import json
import os
import time
from multiprocessing import Pool

import joblib
import numpy as np
import pandas as pd
from scipy.stats import qmc
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import RBF, ConstantKernel, WhiteKernel
from sklearn.model_selection import train_test_split

from .factory import DATA
from .physics import run_kwargs

INPUTS = ["loading_ratio", "porosity", "fc_c_rate"]
BOUNDS = {"loading_ratio": (0.90, 1.12), "porosity": (0.19, 0.30), "fc_c_rate": (0.5, 1.5)}
OUTPUTS = ["capacity_ah", "dcir_mohm", "dt_fc_c", "plating_margin_mv"]
N_RUNS = 420


def sweep(n: int = N_RUNS, workers: int | None = None, seed: int = 11) -> pd.DataFrame:
    lo = np.array([BOUNDS[k][0] for k in INPUTS])
    hi = np.array([BOUNDS[k][1] for k in INPUTS])
    pts = qmc.scale(qmc.LatinHypercube(d=len(INPUTS), seed=seed).random(n), lo, hi)
    # Always include the nominal factory point so the surrogate is anchored where the line runs.
    pts = np.vstack([[1.0, 0.25, 1.0], pts])
    jobs = [dict(loading_ratio=float(a), porosity=float(b), contact_mohm=0.0, fc_c_rate=float(c)) for a, b, c in pts]
    workers = workers or max(1, (os.cpu_count() or 4) - 4)
    t0 = time.perf_counter()
    with Pool(workers) as pool:
        res = list(pool.imap(run_kwargs, jobs, chunksize=4))
    df = pd.DataFrame(res)
    df["run_id"] = [f"TR-{i:04d}" for i in range(len(df))]
    df.to_parquet(DATA / "train_runs.parquet", index=False)
    print(f"{len(df)} training runs in {time.perf_counter() - t0:.0f}s, {(~df.ok).sum()} failed")
    return df


class Surrogate:
    """Normalised inputs and outputs, one GP per output."""

    def __init__(self):
        self.models: dict[str, GaussianProcessRegressor] = {}
        self.x_lo = np.array([BOUNDS[k][0] for k in INPUTS])
        self.x_span = np.array([BOUNDS[k][1] - BOUNDS[k][0] for k in INPUTS])
        self.y_stats: dict[str, tuple[float, float]] = {}

    def _x(self, X) -> np.ndarray:
        return (np.asarray(X, float) - self.x_lo) / self.x_span

    def fit(self, X, Y: pd.DataFrame):
        for out in OUTPUTS:
            y = Y[out].to_numpy()
            mu, sd = float(y.mean()), float(y.std())
            self.y_stats[out] = (mu, sd)
            kernel = ConstantKernel(1.0, (1e-2, 1e2)) * RBF(length_scale=[0.5] * len(INPUTS), length_scale_bounds=(1e-2, 1e2)) + WhiteKernel(1e-4, (1e-8, 1e-1))
            gp = GaussianProcessRegressor(kernel=kernel, normalize_y=False, n_restarts_optimizer=3, random_state=0)
            gp.fit(self._x(X), (y - mu) / sd)
            self.models[out] = gp
        return self

    def predict(self, X) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        xs = self._x(np.atleast_2d(X))
        out = {}
        for k, gp in self.models.items():
            m, s = gp.predict(xs, return_std=True)
            mu, sd = self.y_stats[k]
            out[k] = (m * sd + mu, s * sd)
        return out

    def length_scales(self) -> dict[str, dict[str, float]]:
        return {k: dict(zip(INPUTS, np.round(gp.kernel_.k1.k2.length_scale, 3).tolist())) for k, gp in self.models.items()}


def fit(seed: int = 0) -> dict:
    df = pd.read_parquet(DATA / "train_runs.parquet")
    df = df[df.ok].reset_index(drop=True)
    tr, te = train_test_split(df, test_size=0.2, random_state=seed)
    t0 = time.perf_counter()
    sur = Surrogate().fit(tr[INPUTS], tr)
    fit_s = time.perf_counter() - t0

    pred = sur.predict(te[INPUTS].to_numpy())
    metrics = {"n_train": len(tr), "n_test": len(te), "fit_seconds": round(fit_s, 2), "outputs": {}}
    for out in OUTPUTS:
        m, s = pred[out]
        err = m - te[out].to_numpy()
        inside = np.mean(np.abs(err) <= 1.96 * s)
        metrics["outputs"][out] = dict(
            mae=float(np.mean(np.abs(err))),
            rmse=float(np.sqrt(np.mean(err**2))),
            max_abs=float(np.max(np.abs(err))),
            coverage_95=float(inside),
            range=[float(df[out].min()), float(df[out].max())],
        )
    t1 = time.perf_counter()
    for _ in range(200):
        sur.predict([[1.0, 0.25, 1.0]])
    metrics["predict_ms"] = round((time.perf_counter() - t1) / 200 * 1e3, 3)
    metrics["physics_s_median"] = float(df.solve_s.median())
    metrics["length_scales"] = sur.length_scales()

    # Refit on all data for use.
    final = Surrogate().fit(df[INPUTS], df)
    joblib.dump(final, DATA / "surrogate.joblib")
    (DATA / "surrogate_metrics.json").write_text(json.dumps(metrics, indent=2))
    print(json.dumps(metrics, indent=2))
    return metrics


def load() -> Surrogate:
    return joblib.load(DATA / "surrogate.joblib")


if __name__ == "__main__":
    import sys

    # Re-import through the package so the saved model refers to battery_thread.surrogate.Surrogate,
    # not __main__.Surrogate, and can be loaded from anywhere.
    from battery_thread import surrogate as pkg

    if "--fit-only" not in sys.argv:
        pkg.sweep()
    pkg.fit()
