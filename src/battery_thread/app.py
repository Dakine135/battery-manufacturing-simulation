"""Local playground + companion site.

Run:  uv run uvicorn battery_thread.app:app --port 8000      then open http://localhost:8000
Pages:   /            overview (docs/overview/index.html)
         /designer    Cell Designer: surrogate vs physics, with uncertainty
         /factory     Factory: roll maps, cell results, weld-station control chart
         /trace       Trace: one cell through the graph, with the Cypher that did it
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import factory as fac
from .factory import DATA
from .surrogate import BOUNDS, INPUTS, OUTPUTS, Surrogate, load  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(__file__).resolve().parent / "static"
app = FastAPI(title="Battery Thread")


@app.middleware("http")
async def no_cache(request, call_next):
    # A local learning tool: always serve the latest pages and data, never a stale browser copy.
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.mount("/docs-site", StaticFiles(directory=ROOT / "docs"), name="docs")


@app.get("/")
def home():
    return RedirectResponse("/docs-site/overview/index.html")


for _page in ("designer", "factory", "trace"):
    app.add_api_route(f"/{_page}", (lambda p=_page: FileResponse(STATIC / f"{p}.html")), methods=["GET"], include_in_schema=False)


# ---- data (cached; restart the server after regenerating data) -------------------------------------
@lru_cache
def surrogate() -> Surrogate:
    return load()


@lru_cache
def cells() -> pd.DataFrame:
    c = pd.read_parquet(DATA / "cells.parquet")
    p = pd.read_parquet(DATA / "predictions.parquet")
    keep = ["serial", "plating_risk", "dcir_alarm", "dcir_ewma", "pred_plating_margin_mv", "cal_resid_dcir_mohm", "cal_capacity_ah", "cal_dcir_mohm"]
    return c.merge(p[keep], on="serial")


@lru_cache
def roll_maps() -> pd.DataFrame:
    return pd.read_parquet(DATA / "roll_maps.parquet")


def _json(path: str) -> dict:
    f = DATA / path
    return json.loads(f.read_text()) if f.exists() else {}


def _f(x):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), 5)


# ---- surrogate & physics ------------------------------------------------------------------------
@app.get("/api/meta")
def meta():
    return dict(
        bounds=BOUNDS,
        inputs=INPUTS,
        outputs=OUTPUTS,
        nominal=dict(loading_ratio=1.0, porosity=0.25, fc_c_rate=1.0),
        specs=dict(capacity_min_ah=fac.SPEC_CAPACITY_MIN_AH, dcir_max_mohm=fac.SPEC_DCIR_MAX_MOHM, plating_min_mv=fac.SPEC_PLATING_MIN_MV, overhang_min_mm=fac.SPEC_OVERHANG_MIN_MM),
        formation_loss_note="Physics predicts pre-formation capacity; measured capacity is after formation.",
        surrogate_metrics=_json("surrogate_metrics.json"),
        calibration=_json("calibration.json"),
    )


@app.get("/api/surrogate")
def surrogate_point(loading_ratio: float = 1.0, porosity: float = 0.25, fc_c_rate: float = 1.0):
    pred = surrogate().predict([[loading_ratio, porosity, fc_c_rate]])
    return {k: dict(mean=_f(m[0]), sd=_f(s[0])) for k, (m, s) in pred.items()}


@app.get("/api/surrogate/grid")
def surrogate_grid(output: str = "plating_margin_mv", fc_c_rate: float = 1.0, n: int = 36):
    if output not in OUTPUTS:
        raise HTTPException(400, "unknown output")
    n = max(8, min(n, 60))
    lr = np.linspace(*BOUNDS["loading_ratio"], n)
    po = np.linspace(*BOUNDS["porosity"], n)
    L, P = np.meshgrid(lr, po, indexing="ij")
    X = np.c_[L.ravel(), P.ravel(), np.full(L.size, fc_c_rate)]
    m, s = surrogate().predict(X)[output]
    tr = pd.read_parquet(DATA / "train_runs.parquet")
    near = tr[(tr.ok) & (np.abs(tr.fc_c_rate - fc_c_rate) < 0.1)]
    return dict(
        loading=lr.round(4).tolist(),
        porosity=po.round(4).tolist(),
        mean=m.reshape(n, n).round(4).tolist(),
        sd=s.reshape(n, n).round(4).tolist(),
        train=[dict(l=_f(a), p=_f(b)) for a, b in zip(near.loading_ratio, near.porosity)],
    )


class PhysicsIn(BaseModel):
    loading_ratio: float = Field(1.0, ge=0.85, le=1.15)
    porosity: float = Field(0.25, ge=0.17, le=0.32)
    fc_c_rate: float = Field(1.0, ge=0.3, le=2.0)
    contact_mohm: float = Field(0.0, ge=0.0, le=10.0)


@app.post("/api/physics")
def physics(p: PhysicsIn):
    from .physics import CellStructure, run_eol_test

    r = run_eol_test(CellStructure(p.loading_ratio, p.porosity, p.contact_mohm), p.fc_c_rate, curves=True)
    r["thickness_um"] = CellStructure(p.loading_ratio, p.porosity).thickness_m * 1e6
    r["surrogate"] = surrogate_point(p.loading_ratio, p.porosity, p.fc_c_rate)
    return r


# ---- factory ------------------------------------------------------------------------------------
@app.get("/api/summary")
def summary():
    c = cells()
    return dict(
        cells=len(c),
        results=c.eol_result.value_counts().to_dict(),
        plating_risk=int(c.plating_risk.sum()),
        dcir_alarm_cells=int(c.dcir_alarm.sum()),
        rolls=pd.read_parquet(DATA / "rolls.parquet").to_dict("records"),
        calibration=_json("calibration.json"),
        surrogate_metrics=_json("surrogate_metrics.json"),
    )


@app.get("/api/rollmap/{roll_id}")
def rollmap(roll_id: str, field: str = "loading_ratio", step: int = 2):
    if field not in ("loading_ratio", "porosity"):
        raise HTTPException(400, "field must be loading_ratio or porosity")
    m = roll_maps()
    m = m[m.roll_id == roll_id]
    if m.empty:
        raise HTTPException(404, "no such roll")
    xs = np.sort(m.x_m.unique())[:: max(1, step)]
    ys = np.sort(m.y_mm.unique())
    sub = m[m.x_m.isin(xs)].pivot(index="x_m", columns="y_mm", values=field)
    return dict(roll_id=roll_id, field=field, x_m=xs.round(2).tolist(), y_mm=ys.round(1).tolist(), values=sub.to_numpy().round(5).tolist(), web_mm=fac.WEB_MM, trim_mm=fac.EDGE_TRIM_MM, lane_mm=fac.LANE_MM, lanes=fac.N_LANES)


@app.get("/api/cells")
def cell_list(roll_id: str | None = None):
    c = cells()
    if roll_id:
        c = c[c.anode_roll == roll_id]
    cols = ["serial", "seq", "anode_roll", "lane", "meter_from", "meter_to", "weld_station", "loading_ratio", "porosity", "eol_result", "eol_capacity_ah", "eol_dcir_mohm", "plating_risk", "dcir_alarm", "pred_plating_margin_mv"]
    out = c[cols].copy()
    for k in ("loading_ratio", "porosity", "eol_capacity_ah", "eol_dcir_mohm", "pred_plating_margin_mv"):
        out[k] = out[k].round(4)
    return out.to_dict("records")


@app.get("/api/stations")
def stations():
    c = cells().sort_values("seq")
    cal = _json("calibration.json")
    series = {}
    for st, g in c.groupby("weld_station"):
        g = g.iloc[::2]  # every other cell is plenty for a chart
        series[st] = dict(seq=g.seq.tolist(), ewma=g.dcir_ewma.round(4).tolist(), resid=g.cal_resid_dcir_mohm.round(4).tolist(), fail=(g.eol_result == "FAIL_DCIR").tolist())
    fails = c[c.eol_result == "FAIL_DCIR"]
    first_fail = int(fails.seq.min()) if len(fails) else None
    return dict(series=series, limit=cal.get("dcir_ewma_limit_mohm"), alarms=cal.get("dcir_alarms", {}), golden_cells=cal.get("golden_window_cells"), first_dcir_fail_seq=first_fail, n=len(c))


# ---- graph --------------------------------------------------------------------------------------
@app.get("/api/queries")
def queries():
    from .graph import QUERIES

    return QUERIES


@app.get("/api/query/{name}")
def query(name: str, serial: str | None = None, batch: str | None = None):
    from .graph import QUERIES, run_query

    if name not in QUERIES or name == "trace_paths":
        raise HTTPException(404, "unknown query")
    params = {k: v for k, v in dict(serial=serial, batch=batch).items() if v}
    try:
        return dict(cypher=QUERIES[name]["cypher"], title=QUERIES[name]["title"], params=params, rows=run_query(name, **params))
    except Exception as e:
        raise HTTPException(503, f"Neo4j query failed: {e}")


@app.get("/api/trace/{serial}")
def trace(serial: str):
    from .graph import QUERIES, driver

    try:
        with driver() as d, d.session() as s:
            rows = s.run(QUERIES["trace_cell"]["cypher"], serial=serial).data()
            rec = s.run(QUERIES["trace_paths"]["cypher"], serial=serial).single()
    except Exception as e:
        raise HTTPException(503, f"Neo4j is not reachable: {e}")
    if not rows:
        raise HTTPException(404, "no such cell")
    nodes, edges = {}, set()
    for path in rec["paths"] if rec else []:
        for n in path.nodes:
            props = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in dict(n).items()}
            nodes[n.element_id] = dict(id=n.element_id, label=next(iter(n.labels - {"WeldStation"}), "Node") if len(n.labels) > 1 else next(iter(n.labels)), props=props)
        for r in path.relationships:
            edges.add((r.start_node.element_id, r.end_node.element_id, r.type, json.dumps({k: v for k, v in dict(r).items()}, default=str)))
    return dict(
        rows=rows,
        nodes=list(nodes.values()),
        edges=[dict(source=a, target=b, type=t, props=json.loads(p)) for a, b, t, p in edges],
        cypher=QUERIES["trace_cell"]["cypher"],
    )
