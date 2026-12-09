"""Synthetic factory: coat -> calender -> slit -> cut -> wind -> weld -> CT -> formation -> end-of-line test.

Everything here is invented but sized to be plausible. The point is the data shapes and the causal
chain, not the exact numbers. Run it with:  uv run python -m battery_thread.factory
Outputs go to data/: rolls.parquet, roll_maps.parquet, cells.parquet.
"""
from __future__ import annotations

import os
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

from .physics import FACTORY_FC_C_RATE, LANE_WIDTH_M, NOMINAL_POROSITY, STRIP_LENGTH_M, run_kwargs

DATA = Path(__file__).resolve().parents[2] / "data"
SEED = 2026

# --- Web geometry -----------------------------------------------------------------------------
N_LANES = 8
LANE_MM = LANE_WIDTH_M * 1e3  # 65 mm, the electrode height of a 21700 jellyroll
EDGE_TRIM_MM = 15.0  # trimmed off each web edge and scrapped
WEB_MM = N_LANES * LANE_MM + 2 * EDGE_TRIM_MM  # 550 mm
ROLL_LENGTH_M = 200.0
CELL_PITCH_M = 1.60  # 1.58 m strip + cut waste
DX_M, DY_MM = 0.5, 5.0

# --- Process ----------------------------------------------------------------------------------
CALENDER_COMPLIANCE = 0.5  # 0 = fixed final thickness (all extra loading becomes density), 1 = fixed porosity
EDGE_DRIVE_SIDE = 0.35  # extra loading at the drive-side (right) web edge, decaying inward
EDGE_OPERATOR_SIDE = 0.15
EDGE_DECAY_MM = 22.0

# --- Specs (measured unless noted) ------------------------------------------------------------
SPEC_CAPACITY_MIN_AH = 4.65
SPEC_DCIR_MAX_MOHM = 32.0
SPEC_OVERHANG_MIN_MM = 0.25
SPEC_PLATING_MIN_MV = -10.0  # model-only guard band, checked on predictions, never measured

# --- Hidden truths the physics model does not know about ----------------------------------------
FORMATION_LOSS_MEAN, FORMATION_LOSS_SD = 0.065, 0.004  # lithium consumed by SEI during formation
WELD_BASELINE_MOHM, WELD_BASELINE_SD = 0.40, 0.08
DRIFT_STATION = "W-3"
DRIFT_START_FRAC, DRIFT_MAX_MOHM = 0.50, 3.5
NOISE = dict(capacity_ah=0.010, dcir_mohm=0.15, dt_fc_c=0.15)

ROLLS = [
    # roll_id, slurry batch, calender pressure MPa, coated (ISO), excursion (start m, end m, depth)
    dict(roll_id="A-001", slurry_batch="SB-01", calender_mpa=30.0, coated="2026-11-30T07:10", excursion=None, phase=0.0),
    dict(roll_id="A-002", slurry_batch="SB-01", calender_mpa=30.0, coated="2026-11-30T13:40", excursion=None, phase=1.7),
    dict(roll_id="A-003", slurry_batch="SB-02", calender_mpa=30.5, coated="2026-12-01T07:05", excursion=(118.0, 127.0, -0.06), phase=3.1),
]
SLURRY = {
    "SB-01": dict(graphite_lot="GL-2611-A", binder_lot="CMC-0915", solids_pct=48.2, viscosity_pa_s=3.1, mixed="2026-11-29T15:00"),
    "SB-02": dict(graphite_lot="GL-2611-B", binder_lot="CMC-0915", solids_pct=47.6, viscosity_pa_s=2.8, mixed="2026-11-30T16:20"),
}


def target_porosity(calender_mpa: float) -> float:
    """Toy calender law: more pressure, lower porosity. 30 MPa gives the Chen2020 nominal 0.25."""
    return NOMINAL_POROSITY - 0.0045 * (calender_mpa - 30.0)


def calendered_porosity(loading: np.ndarray, eps_target: float) -> np.ndarray:
    """With a fixed roll gap, extra loading is only partly taken up as extra thickness; the rest densifies."""
    solid = (1 - eps_target) * loading
    rel_thickness = 1 + CALENDER_COMPLIANCE * (loading - 1)
    return 1 - solid / rel_thickness


def roll_map(roll: dict, rng: np.random.Generator) -> pd.DataFrame:
    x = np.arange(0, ROLL_LENGTH_M + 1e-9, DX_M)
    y = np.arange(DY_MM / 2, WEB_MM, DY_MM)
    X, Y = np.meshgrid(x, y, indexing="ij")
    edge = EDGE_OPERATOR_SIDE * np.exp(-Y / EDGE_DECAY_MM) + EDGE_DRIVE_SIDE * np.exp(-(WEB_MM - Y) / EDGE_DECAY_MM)
    drift = 0.008 * np.sin(2 * np.pi * X / 120.0 + roll["phase"])
    exc = np.zeros_like(X)
    if roll["excursion"]:
        a, b, depth = roll["excursion"]
        exc = depth / (1 + np.exp(-(X - a) / 0.8)) / (1 + np.exp((X - b) / 0.8))
    # Smooth noise: random field blurred along the web.
    raw = rng.normal(0, 0.004, X.shape)
    k = np.ones(9) / 9
    noise = np.apply_along_axis(lambda v: np.convolve(v, k, mode="same"), 0, raw) * 3
    loading = 1 + edge + drift + exc + noise
    eps = calendered_porosity(loading, target_porosity(roll["calender_mpa"]))
    return pd.DataFrame(dict(roll_id=roll["roll_id"], x_m=X.ravel(), y_mm=Y.ravel(), loading_ratio=loading.ravel(), porosity=eps.ravel()))


def cut_cells(roll: dict, rmap: pd.DataFrame) -> list[dict]:
    cells = []
    n_per_lane = int(ROLL_LENGTH_M // CELL_PITCH_M)
    for lane in range(N_LANES):
        y0 = EDGE_TRIM_MM + lane * LANE_MM
        in_lane = rmap[(rmap.y_mm >= y0) & (rmap.y_mm < y0 + LANE_MM)]
        for k in range(n_per_lane):
            m0 = k * CELL_PITCH_M
            seg = in_lane[(in_lane.x_m >= m0) & (in_lane.x_m < m0 + STRIP_LENGTH_M)]
            cells.append(
                dict(
                    anode_roll=roll["roll_id"],
                    lane=lane + 1,
                    meter_from=round(m0, 2),
                    meter_to=round(m0 + STRIP_LENGTH_M, 2),
                    cross_from_mm=y0,
                    cross_to_mm=y0 + LANE_MM,
                    loading_ratio=float(seg.loading_ratio.mean()),
                    porosity=float(seg.porosity.mean()),
                    porosity_min=float(seg.porosity.min()),
                )
            )
    return cells


def build(workers: int | None = None) -> pd.DataFrame:
    rng = np.random.default_rng(SEED)
    DATA.mkdir(exist_ok=True)

    maps, cells = [], []
    for roll in ROLLS:
        m = roll_map(roll, rng)
        maps.append(m)
        cells += cut_cells(roll, m)
    roll_maps = pd.concat(maps, ignore_index=True)
    cdf = pd.DataFrame(cells)

    # Assembly order: roll by roll, along the web, all lanes wound in parallel.
    cdf = cdf.sort_values(["anode_roll", "meter_from", "lane"]).reset_index(drop=True)
    n = len(cdf)
    cdf["seq"] = np.arange(n)
    cdf["serial"] = [f"M50-{26_120_000 + i:08d}" for i in range(n)]
    start = pd.Timestamp("2026-12-02T06:00")
    cdf["wound_at"] = start + pd.to_timedelta(cdf.seq * 14.4, unit="s")  # ~250 cells/hour
    cdf["cathode_roll"] = cdf.anode_roll.str.replace("A-", "C-")
    cdf["winder"] = np.where(cdf.lane <= 4, "WND-1", "WND-2")
    stations = ["W-1", "W-2", "W-3", "W-4"]
    # Each cell goes to whichever welder is free: random, so stations do not line up with lanes.
    cdf["weld_station"] = np.random.default_rng(SEED + 1).choice(stations, n)

    frac = cdf.seq / (n - 1)
    contact = rng.normal(WELD_BASELINE_MOHM, WELD_BASELINE_SD, n)
    drift = np.where((cdf.weld_station == DRIFT_STATION) & (frac > DRIFT_START_FRAC), DRIFT_MAX_MOHM * (frac - DRIFT_START_FRAC) / (1 - DRIFT_START_FRAC), 0.0)
    cdf["true_contact_mohm"] = np.clip(contact, 0.05, None) + drift

    # CT inspection, from published brand-name 18650 distributions, plus a few planted rejects.
    cdf["ct_overhang_median_mm"] = rng.normal(0.526, 0.041, n)
    cdf["ct_overhang_min_mm"] = cdf.ct_overhang_median_mm - np.abs(rng.normal(0.16, 0.035, n))
    cdf["ct_alignment_mm"] = np.abs(rng.normal(0.298, 0.05, n))
    bad = rng.choice(n, 4, replace=False)
    cdf.loc[bad, "ct_overhang_min_mm"] = rng.uniform(0.05, 0.2, 4)
    cdf["ct_scanned_at"] = cdf.wound_at + pd.Timedelta(hours=1.5)

    # "True factory" physics: the real cell includes its weld's contact resistance.
    jobs = [dict(loading_ratio=r.loading_ratio, porosity=r.porosity, contact_mohm=r.true_contact_mohm, fc_c_rate=FACTORY_FC_C_RATE) for r in cdf.itertuples()]
    workers = workers or max(1, (os.cpu_count() or 4) - 4)
    t0 = time.perf_counter()
    print(f"Simulating {n} cells on {workers} processes...", flush=True)
    with Pool(workers) as pool:
        res = []
        for i, r in enumerate(pool.imap(run_kwargs, jobs, chunksize=8)):
            res.append(r)
            if (i + 1) % 250 == 0:
                print(f"  {i + 1}/{n}  {time.perf_counter() - t0:.0f}s", flush=True)
    sim = pd.DataFrame(res)
    for col in ["capacity_ah", "dcir_mohm", "dt_fc_c", "plating_margin_mv"]:
        cdf["true_" + col] = sim[col].values
    cdf["sim_ok"] = sim["ok"].values

    # Formation consumes lithium (SEI); the test equipment adds noise.
    cdf["formation_loss"] = rng.normal(FORMATION_LOSS_MEAN, FORMATION_LOSS_SD, n)
    cdf["eol_capacity_ah"] = cdf.true_capacity_ah * (1 - cdf.formation_loss) + rng.normal(0, NOISE["capacity_ah"], n)
    cdf["eol_dcir_mohm"] = cdf.true_dcir_mohm + rng.normal(0, NOISE["dcir_mohm"], n)
    cdf["eol_dt_fc_c"] = cdf.true_dt_fc_c + rng.normal(0, NOISE["dt_fc_c"], n)
    cdf["eol_tested_at"] = cdf.wound_at + pd.Timedelta(days=9)

    result = np.full(n, "PASS", dtype=object)
    result[cdf.eol_dcir_mohm > SPEC_DCIR_MAX_MOHM] = "FAIL_DCIR"
    result[cdf.eol_capacity_ah < SPEC_CAPACITY_MIN_AH] = "FAIL_CAPACITY"
    result[cdf.ct_overhang_min_mm < SPEC_OVERHANG_MIN_MM] = "REJECT_CT"
    cdf["eol_result"] = result

    rolls = pd.DataFrame(
        [
            dict(
                roll_id=r["roll_id"],
                electrode="anode",
                slurry_batch=r["slurry_batch"],
                calender_mpa=r["calender_mpa"],
                target_porosity=target_porosity(r["calender_mpa"]),
                coated_at=r["coated"],
                length_m=ROLL_LENGTH_M,
                web_mm=WEB_MM,
                coater="CT-1",
                calender="CAL-1",
                **SLURRY[r["slurry_batch"]],
            )
            for r in ROLLS
        ]
    )
    roll_maps.to_parquet(DATA / "roll_maps.parquet", index=False)
    rolls.to_parquet(DATA / "rolls.parquet", index=False)
    cdf.to_parquet(DATA / "cells.parquet", index=False)
    print(f"Done in {time.perf_counter() - t0:.0f}s. Results:\n{cdf.eol_result.value_counts().to_string()}")
    print(f"Solver failures: {(~cdf.sim_ok).sum()}")
    return cdf


if __name__ == "__main__":
    build()
