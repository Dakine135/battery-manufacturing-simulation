"""Build the hosted copy of the playground: plain files any static host can serve.

The hosted copy has no Python server, Neo4j or PyBaMM, so everything the pages ask the server for is
worked out here and written to build/site/data/. static/static-api.js answers the pages' /api/...
calls from those files in the browser:

    data endpoints        -> the same JSON the live server returns, one file per request
    Neo4j trace / queries -> run once here against the live graph and saved (the pages still show the Cypher)
    GP surrogate          -> the fitted model's numbers (gp.json + gp.bin); the browser evaluates it exactly
    PyBaMM physics        -> a grid of runs done here; the browser snaps to the nearest one and says so

Neo4j must be running. Physics runs are cached in build/physics-cache/, so a rebuild only solves new points.

    uv run python -m battery_thread.export_static          then deploy:  cf deploy build/site
"""
from __future__ import annotations

import itertools
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient

from . import app as appmod
from .factory import DATA

ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(__file__).resolve().parent / "static"
OUT = ROOT / "build" / "site"
CACHE = ROOT / "build" / "physics-cache"
PAGES = ("designer", "factory", "trace", "inside", "xray", "line")

# Cell Designer grid: covers the sliders and lands exactly on every preset.
DESIGN = dict(
    loading_ratio=[0.90, 0.94, 0.97, 1.0, 1.03, 1.056, 1.08, 1.10, 1.12],
    porosity=[0.19, 0.20, 0.21, 0.229, 0.25, 0.271, 0.30],
    fc_c_rate=[0.5, 0.75, 1.0, 1.2, 1.4, 1.5],
    contact_mohm=[0.0, 0.4, 1.5, 3.3, 5.0],
)
# Inside-the-cell grid: structures x C-rates, for charge and discharge; includes every preset.
FIELD_STRUCTURES = list(itertools.product([0.92, 1.0, 1.056, 1.10], [0.21, 0.229, 0.25, 0.271]))
FIELD_RATES = {"charge": [0.33, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0], "discharge": [0.33, 0.5, 1.0, 1.5, 2.0, 3.0]}


def _write(rel: str, obj) -> None:
    f = OUT / "data" / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(obj, separators=(",", ":"), allow_nan=False), encoding="utf-8")


# ---- pages ----------------------------------------------------------------------------------------
def copy_pages() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(STATIC, OUT / "static")
    common = OUT / "static" / "common.js"
    src = common.read_text(encoding="utf-8")
    flag = "var STATIC_SITE = false;"
    assert flag in src, "common.js no longer has the STATIC_SITE flag line"
    common.write_text(src.replace(flag, "var STATIC_SITE = true;"), encoding="utf-8")
    for p in PAGES:  # served at /designer etc. (the host maps extensionless paths to .html)
        shutil.copy(STATIC / f"{p}.html", OUT / f"{p}.html")
    shutil.copytree(ROOT / "docs", OUT / "docs-site")
    shutil.copy(STATIC / "home.html", OUT / "index.html")


# ---- data endpoints -------------------------------------------------------------------------------
def export_data() -> None:
    c = TestClient(appmod.app)

    def get(url):
        r = c.get(url)
        r.raise_for_status()
        return r.json()

    for name in ("summary", "stations", "line", "queries", "meta", "cells"):
        _write(f"{name}.json", get(f"/api/{name}"))
    for roll in sorted(appmod.roll_maps().roll_id.unique()):
        for field in ("loading_ratio", "porosity"):
            _write(f"rollmap/{roll}_{field}.json", get(f"/api/rollmap/{roll}?field={field}&step=2"))
    from .graph import QUERIES

    for name in QUERIES:
        if name in ("trace_cell", "trace_paths"):
            continue
        r = c.get(f"/api/query/{name}?batch=SB-02")
        if r.is_success:
            _write(f"query/{name}.json", r.json())
        else:
            print(f"  query {name} skipped: {r.status_code} {r.text[:120]}")

    serials = appmod.cells().serial.tolist()
    appmod.roll_maps()  # load the cached frames once, before the threads share them
    t0 = time.perf_counter()

    def one(s):
        _write(f"cell/{s}.json", jsonable_encoder(appmod.cell_detail(s)))
        _write(f"trace/{s}.json", jsonable_encoder(appmod.trace(s)))

    with ThreadPoolExecutor(8) as ex:
        list(ex.map(one, serials))
    print(f"  {len(serials)} cells and traces in {time.perf_counter() - t0:.0f}s")


# ---- surrogate ------------------------------------------------------------------------------------
def export_surrogate() -> None:
    from .surrogate import BOUNDS, INPUTS, OUTPUTS

    sur = appmod.surrogate()
    parts, at, models = [], 0, {}
    for out in OUTPUTS:
        gp = sur.models[out]
        k = gp.kernel_  # ConstantKernel * RBF(ARD) + WhiteKernel
        X, alpha, L = np.asarray(gp.X_train_, float), np.asarray(gp.alpha_, float).ravel(), np.asarray(gp.L_, float)
        n = len(X)
        packed = L[np.tril_indices(n)]  # row-major lower triangle
        mu, sd = sur.y_stats[out]
        models[out] = dict(n=n, c=float(k.k1.k1.constant_value), ls=np.atleast_1d(k.k1.k2.length_scale).astype(float).tolist(), w=float(k.k2.noise_level),
                           y_mu=mu, y_sd=sd, x_at=at, a_at=at + 3 * n, l_at=at + 4 * n)
        parts += [X.ravel(), alpha, packed]
        at += 4 * n + len(packed)
    np.concatenate(parts).astype("<f8").tofile(OUT / "data" / "gp.bin")
    tr = pd.read_parquet(DATA / "train_runs.parquet")
    tr = tr[tr.ok]
    _write("gp.json", dict(inputs=INPUTS, outputs=OUTPUTS, bounds=BOUNDS, x_lo=sur.x_lo.tolist(), x_span=sur.x_span.tolist(), models=models,
                           train=np.round(tr[INPUTS].to_numpy(), 4).tolist()))
    # Self-check: the same arithmetic as static-api.js, in numpy, against scikit-learn.
    pts = np.array([[1.0, 0.25, 1.0], [0.93, 0.21, 1.4], [1.11, 0.29, 0.6]])
    ref = sur.predict(pts)
    for out, mdl in models.items():
        z = (pts - sur.x_lo) / sur.x_span
        gp = sur.models[out]
        kx = mdl["c"] * np.exp(-0.5 * (((z[:, None, :] - gp.X_train_[None]) / mdl["ls"]) ** 2).sum(-1))
        m = kx @ gp.alpha_.ravel() * mdl["y_sd"] + mdl["y_mu"]
        v = np.linalg.solve(gp.L_, kx.T)
        s = np.sqrt(np.maximum(0, mdl["c"] + mdl["w"] - (v * v).sum(0))) * mdl["y_sd"]
        assert np.allclose(m, ref[out][0], rtol=1e-6, atol=1e-6) and np.allclose(s, ref[out][1], rtol=1e-4, atol=1e-6), out
    print(f"  surrogate: {len(OUTPUTS)} GPs, {(OUT / 'data' / 'gp.bin').stat().st_size / 1e6:.1f} MB, matches scikit-learn")


# ---- physics grids (run in worker processes; cached) -------------------------------------------------
def _key(prefix, vals) -> str:
    return prefix + "_" + "_".join(f"{v}" for v in vals) + ".json"


def _solve_design(v):
    from .physics import CellStructure, run_eol_test

    f = CACHE / _key("d", v)
    if not f.exists():
        try:
            r = run_eol_test(CellStructure(v[0], v[1], v[3]), v[2], curves=True)
            r["thickness_um"] = CellStructure(v[0], v[1]).thickness_m * 1e6
        except Exception as e:
            r = dict(error=str(e)[:200])
        f.write_text(json.dumps(r, default=float), encoding="utf-8")
    return v, f.name


def _solve_fields(v):
    from .physics import CellStructure, fields

    f = CACHE / _key("f", v)
    if not f.exists():
        try:
            r = fields(CellStructure(v[2], v[3]), v[1], v[0])
        except Exception as e:
            r = dict(error=str(e)[:200])
        f.write_text(json.dumps(r, default=float), encoding="utf-8")
    return v, f.name


def export_physics(workers: int) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    design = list(itertools.product(*DESIGN.values()))
    fieldruns = [(m, c, l, p) for m, rates in FIELD_RATES.items() for c in rates for l, p in FIELD_STRUCTURES]
    t0 = time.perf_counter()
    with Pool(workers) as pool:
        d_done = pool.map(_solve_design, design, chunksize=2)
        f_done = pool.map(_solve_fields, fieldruns, chunksize=1)
    print(f"  physics: {len(design)} designer runs, {len(fieldruns)} field runs in {time.perf_counter() - t0:.0f}s")

    sur = appmod.surrogate()
    runs, failed = [], 0
    for v, name in d_done:
        r = json.loads((CACHE / name).read_text(encoding="utf-8"))
        if "error" in r:
            failed += 1
            continue
        r["surrogate"] = appmod.surrogate_point(v[0], v[1], v[2])
        _write(f"physics/{name}", r)
        runs.append(dict(v=list(v), f=name))
    spans = [max(a) - min(a) for a in DESIGN.values()]
    _write("physics/index.json", dict(keys=list(DESIGN), span=spans, runs=runs))

    fruns = []
    for v, name in f_done:
        src = CACHE / name
        if "error" in json.loads(src.read_text(encoding="utf-8")):
            failed += 1
            continue
        (OUT / "data" / "fields").mkdir(parents=True, exist_ok=True)
        shutil.copy(src, OUT / "data" / "fields" / name)
        fruns.append(dict(v=list(v), f=name))
    _write("fields/index.json", dict(keys=["mode", "c_rate", "loading_ratio", "porosity"], span=[1, 2.7, 0.22, 0.11], runs=fruns))
    print(f"  {failed} physics solves failed and were left out")


def main() -> None:
    workers = int(os.environ.get("EXPORT_WORKERS", max(1, (os.cpu_count() or 4) - 4)))
    print("copying pages"); copy_pages()
    print("exporting data (needs Neo4j)"); export_data()
    print("exporting surrogate"); export_surrogate()
    if "--no-physics" not in sys.argv:
        print("physics grids"); export_physics(workers)
    files = [f for f in OUT.rglob("*") if f.is_file()]
    print(f"done: {len(files)} files, {sum(f.stat().st_size for f in files) / 1e6:.0f} MB in {OUT}")


if __name__ == "__main__":
    main()
