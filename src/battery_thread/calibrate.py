"""Calibration and anomaly detection: physics first, data second.

For every cell:
    predicted   = GP surrogate of the physics model at the cell's structure (what physics thinks)
    residual    = measured - predicted                         (what physics missed)

1. Calibrate on a "golden window" (the first 30 % of production, before anything drifts): fit a small
   GP discrepancy model  residual ~ f(loading_ratio, porosity).  It learns what the physics leaves out
   everywhere: lithium lost in formation (capacity) and baseline weld contact resistance (DCIR).
   The weld station is deliberately NOT a feature: a station effect is what we want to catch, not absorb.
2. Calibrated prediction = predicted + discrepancy.
3. Monitor: calibrated residual per weld station, smoothed with an EWMA control chart. Limits come from
   the golden window. The first sustained breach is the anomaly alarm.
4. Plating risk: the predicted anode potential (a virtual sensor, never measured) against the guard band.

Run:  uv run python -m battery_thread.calibrate     -> data/predictions.parquet, data/calibration.json
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import RBF, ConstantKernel, WhiteKernel

from .factory import DATA, SPEC_PLATING_MIN_MV
from .physics import FACTORY_FC_C_RATE
from .surrogate import Surrogate, load  # noqa: F401  (Surrogate needed to unpickle)

GOLDEN_FRAC = 0.30
EWMA_LAMBDA = 0.10
SIGMA_LIMIT = 3.0
MEASURED = {"capacity_ah": "eol_capacity_ah", "dcir_mohm": "eol_dcir_mohm", "dt_fc_c": "eol_dt_fc_c"}


def _discrepancy_gp(X: np.ndarray, r: np.ndarray) -> GaussianProcessRegressor:
    k = ConstantKernel(1.0) * RBF([0.05, 0.02], (1e-3, 10.0)) + WhiteKernel(0.1, (1e-6, 10.0))
    gp = GaussianProcessRegressor(k, normalize_y=True, random_state=0)
    # Subsample for speed: the discrepancy is smooth, a few hundred points are plenty.
    idx = np.random.default_rng(0).choice(len(X), min(400, len(X)), replace=False)
    return gp.fit(X[idx], r[idx])


def run() -> tuple[pd.DataFrame, dict]:
    cells = pd.read_parquet(DATA / "cells.parquet").sort_values("seq").reset_index(drop=True)
    sur = load()
    X3 = np.c_[cells.loading_ratio, cells.porosity, np.full(len(cells), FACTORY_FC_C_RATE)]
    pred = sur.predict(X3)
    out = cells[["serial", "seq", "anode_roll", "lane", "meter_from", "weld_station", "loading_ratio", "porosity", "eol_result"]].copy()
    for k, (m, s) in pred.items():
        out["pred_" + k] = m
        out["pred_" + k + "_sd"] = s

    n = len(out)
    golden = out.seq < GOLDEN_FRAC * n
    X2 = np.c_[out.loading_ratio, out.porosity]
    info: dict = {"golden_window_cells": int(golden.sum()), "ewma_lambda": EWMA_LAMBDA, "sigma_limit": SIGMA_LIMIT, "outputs": {}}

    for k, col in MEASURED.items():
        res = cells[col].to_numpy() - out["pred_" + k].to_numpy()
        out["resid_" + k] = res
        gp = _discrepancy_gp(X2[golden], res[golden])
        disc = gp.predict(X2)
        out["cal_" + k] = out["pred_" + k] + disc
        cres = cells[col].to_numpy() - out["cal_" + k].to_numpy()
        out["cal_resid_" + k] = cres
        sd = float(np.std(cres[golden]))
        info["outputs"][k] = dict(
            raw_bias=float(np.mean(res[golden])),
            raw_mae=float(np.mean(np.abs(res))),
            calibrated_mae_golden=float(np.mean(np.abs(cres[golden]))),
            calibrated_sd_golden=sd,
            relative_bias_pct=float(np.mean(res[golden] / out["pred_" + k][golden]) * 100),
        )

    # EWMA control chart of calibrated DCIR residual, per weld station.
    sd = info["outputs"]["dcir_mohm"]["calibrated_sd_golden"]
    lim = SIGMA_LIMIT * sd * np.sqrt(EWMA_LAMBDA / (2 - EWMA_LAMBDA))
    info["dcir_ewma_limit_mohm"] = float(lim)
    out["dcir_ewma"] = np.nan
    alarms = {}
    for st, g in out.groupby("weld_station"):
        e, vals = 0.0, []
        for v in g.cal_resid_dcir_mohm:
            e = EWMA_LAMBDA * v + (1 - EWMA_LAMBDA) * e
            vals.append(e)
        out.loc[g.index, "dcir_ewma"] = vals
        over = np.array(vals) > lim
        # first index where the limit is breached on 5 consecutive cells from that station
        run_len, first = 0, None
        for i, o in enumerate(over):
            run_len = run_len + 1 if o else 0
            if run_len == 5:
                first = g.index[i - 4]
                break
        alarms[st] = None if first is None else dict(serial=out.loc[first, "serial"], seq=int(out.loc[first, "seq"]))
    info["dcir_alarms"] = alarms
    out["dcir_alarm"] = False
    for st, a in alarms.items():
        if a:
            out.loc[(out.weld_station == st) & (out.seq >= a["seq"]), "dcir_alarm"] = True

    out["plating_risk"] = out.pred_plating_margin_mv < SPEC_PLATING_MIN_MV
    info["plating_risk_cells"] = int(out.plating_risk.sum())
    info["plating_risk_by_lane"] = out.groupby("lane").plating_risk.sum().astype(int).to_dict()
    # How well did the virtual sensor do against the (hidden) truth?
    truth = cells.true_plating_margin_mv < SPEC_PLATING_MIN_MV
    info["plating_virtual_sensor"] = dict(
        true_risk_cells=int(truth.sum()),
        caught=int((truth & out.plating_risk).sum()),
        false_alarms=int((~truth & out.plating_risk).sum()),
    )
    out.to_parquet(DATA / "predictions.parquet", index=False)
    (DATA / "calibration.json").write_text(json.dumps(info, indent=2, default=str))
    print(json.dumps(info, indent=2, default=str))
    return out, info


if __name__ == "__main__":
    run()
