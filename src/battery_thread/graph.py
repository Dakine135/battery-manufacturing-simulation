"""Load the digital thread into Neo4j and hold the named trace queries.

Model (material flows left to right; everything known about a cell hangs off it):

  (RawMaterialLot)-[:CONSUMED_IN]->(SlurryBatch)-[:COATED_INTO]->(ElectrodeRoll)
  (ElectrodeRoll)-[:CUT_INTO {lane, meter_from, meter_to, cross_from_mm, cross_to_mm, loading_ratio, porosity}]->(ElectrodeStrip)
  (ElectrodeStrip)-[:WOUND_INTO]->(Cell)
  (ElectrodeRoll)-[:PROCESSED_ON {step}]->(Equipment)        coater, calender
  (Cell)-[:WOUND_ON]->(Equipment)   (Cell)-[:WELDED_AT]->(Equipment:WeldStation)
  (Cell)-[:INSPECTED_BY]->(CTInspection)   (Cell)-[:TESTED_BY]->(EOLTest)
  (Cell)-[:PREDICTED_BY]->(Prediction)-[:MADE_WITH]->(Model)

Labels follow the vocabulary of BattINFO / EMMO battery concepts (electrode, coating, cell, test);
they are not mapped to the ontology's formal IRIs.

Bulky data stays out of the graph: each ElectrodeRoll carries `map_uri` pointing at its thickness map
in Parquet. The hidden "truths" of the simulation (true contact resistance etc.) are never loaded.

Run:  uv run python -m battery_thread.graph
"""
from __future__ import annotations

import json
import os
import time

import numpy as np
import pandas as pd
from neo4j import GraphDatabase

from .factory import DATA, SLURRY, SPEC_CAPACITY_MIN_AH, SPEC_DCIR_MAX_MOHM, SPEC_OVERHANG_MIN_MM, SPEC_PLATING_MIN_MV

URI = os.environ.get("NEO4J_URI", "bolt://127.0.0.1:7687")  # not localhost: Windows tries IPv6 first and stalls
AUTH = ("neo4j", os.environ.get("NEO4J_PASSWORD", "battery-thread-dev"))
MODEL_ID = "gp-surrogate+discrepancy"
MODEL_VERSION = "2026.12.0"


def driver():
    return GraphDatabase.driver(URI, auth=AUTH)


def wait_for_neo4j(timeout_s: int = 120):
    t0 = time.time()
    while True:
        try:
            with driver() as d:
                d.verify_connectivity()
            return
        except Exception:
            if time.time() - t0 > timeout_s:
                raise
            time.sleep(2)


CONSTRAINTS = [
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:RawMaterialLot) REQUIRE n.lot_id IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:SlurryBatch) REQUIRE n.batch_id IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:ElectrodeRoll) REQUIRE n.roll_id IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:ElectrodeStrip) REQUIRE n.strip_id IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Cell) REQUIRE n.serial IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Equipment) REQUIRE n.equipment_id IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:CTInspection) REQUIRE n.inspection_id IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:EOLTest) REQUIRE n.test_id IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Prediction) REQUIRE n.prediction_id IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Model) REQUIRE n.model_key IS UNIQUE",
    "CREATE INDEX IF NOT EXISTS FOR (n:EOLTest) ON (n.result)",
    "CREATE INDEX IF NOT EXISTS FOR (n:Prediction) ON (n.plating_risk)",
]


def _rows(df: pd.DataFrame) -> list[dict]:
    recs = df.to_dict("records")
    for r in recs:
        for k, v in r.items():
            if isinstance(v, (np.floating,)):
                r[k] = float(v)
            elif isinstance(v, (np.integer,)):
                r[k] = int(v)
            elif isinstance(v, (np.bool_,)):
                r[k] = bool(v)
            elif isinstance(v, pd.Timestamp):
                r[k] = v.isoformat()
    return recs


def _batched(session, query: str, rows: list[dict], size: int = 1000):
    for i in range(0, len(rows), size):
        session.run(query, rows=rows[i : i + size]).consume()


def load(reset: bool = True):
    rolls = pd.read_parquet(DATA / "rolls.parquet")
    cells = pd.read_parquet(DATA / "cells.parquet")
    preds = pd.read_parquet(DATA / "predictions.parquet")
    metrics = json.loads((DATA / "surrogate_metrics.json").read_text())
    calib = json.loads((DATA / "calibration.json").read_text())
    cells = cells.merge(preds[[c for c in preds.columns if c.startswith(("pred_", "cal_", "resid_")) or c in ("serial", "plating_risk", "dcir_alarm", "dcir_ewma")]], on="serial")

    wait_for_neo4j()
    t0 = time.perf_counter()
    with driver() as d, d.session() as s:
        if reset:
            s.run("MATCH (n) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 5000 ROWS").consume()
        for c in CONSTRAINTS:
            s.run(c).consume()

        # Raw lots, slurry batches, equipment
        lots = []
        for b, v in SLURRY.items():
            lots += [dict(lot_id=v["graphite_lot"], material="graphite-SiOx", batch=b), dict(lot_id=v["binder_lot"], material="CMC/SBR binder", batch=b)]
        s.run(
            """UNWIND $rows AS r
               MERGE (l:RawMaterialLot {lot_id: r.lot_id}) SET l.material = r.material
               MERGE (b:SlurryBatch {batch_id: r.batch})
               MERGE (l)-[:CONSUMED_IN]->(b)""",
            rows=lots,
        ).consume()
        s.run(
            """UNWIND $rows AS r MATCH (b:SlurryBatch {batch_id: r.batch_id})
               SET b.solids_pct = r.solids_pct, b.viscosity_pa_s = r.viscosity_pa_s, b.mixed_at = r.mixed""",
            rows=[dict(batch_id=k, **v) for k, v in SLURRY.items()],
        ).consume()
        equip = [("CT-1", "Coater"), ("CAL-1", "Calender"), ("WND-1", "Winder"), ("WND-2", "Winder")] + [(f"W-{i}", "WeldStation") for i in range(1, 5)] + [("CT-SCAN-1", "XRayCT"), ("EOL-1", "Cycler")]
        s.run(
            """UNWIND $rows AS r MERGE (e:Equipment {equipment_id: r.id}) SET e.type = r.type
               WITH e, r WHERE r.type = 'WeldStation' SET e:WeldStation""",
            rows=[dict(id=i, type=t) for i, t in equip],
        ).consume()

        # Rolls: anode rolls carry the real variation; cathode rolls are nominal, present for genealogy.
        roll_rows = _rows(rolls)
        for r in roll_rows:
            r["map_uri"] = f"data/roll_maps.parquet?roll_id={r['roll_id']}"
        cathode_rows = [dict(roll_id=r["roll_id"].replace("A-", "C-"), electrode="cathode", slurry_batch=r["slurry_batch"].replace("SB-", "SC-"), length_m=r["length_m"]) for r in roll_rows]
        s.run(
            """UNWIND $rows AS r
               MERGE (x:ElectrodeRoll {roll_id: r.roll_id})
               SET x.electrode = r.electrode, x.calender_mpa = r.calender_mpa, x.target_porosity = r.target_porosity,
                   x.coated_at = r.coated_at, x.length_m = r.length_m, x.web_mm = r.web_mm, x.map_uri = r.map_uri
               WITH x, r MATCH (b:SlurryBatch {batch_id: r.slurry_batch}) MERGE (b)-[:COATED_INTO]->(x)
               WITH x, r MATCH (c:Equipment {equipment_id: r.coater}) MERGE (x)-[:PROCESSED_ON {step: 'coating'}]->(c)
               WITH x, r MATCH (k:Equipment {equipment_id: r.calender}) MERGE (x)-[:PROCESSED_ON {step: 'calendering', pressure_mpa: r.calender_mpa}]->(k)""",
            rows=roll_rows,
        ).consume()
        s.run(
            """UNWIND $rows AS r
               MERGE (b:SlurryBatch {batch_id: r.slurry_batch}) SET b.electrode = 'cathode'
               MERGE (x:ElectrodeRoll {roll_id: r.roll_id}) SET x.electrode = 'cathode', x.length_m = r.length_m
               MERGE (b)-[:COATED_INTO]->(x)""",
            rows=cathode_rows,
        ).consume()

        # Cells and their strips
        c = cells.copy()
        c["anode_strip"] = c.serial + "-A"
        c["cathode_strip"] = c.serial + "-C"
        rows = _rows(c)
        _batched(
            s,
            """UNWIND $rows AS r
               MATCH (ar:ElectrodeRoll {roll_id: r.anode_roll}), (cr:ElectrodeRoll {roll_id: r.cathode_roll})
               CREATE (cell:Cell {serial: r.serial, seq: r.seq, wound_at: datetime(r.wound_at)})
               CREATE (a:ElectrodeStrip {strip_id: r.anode_strip, electrode: 'anode'})
               CREATE (k:ElectrodeStrip {strip_id: r.cathode_strip, electrode: 'cathode'})
               CREATE (ar)-[:CUT_INTO {lane: r.lane, meter_from: r.meter_from, meter_to: r.meter_to,
                        cross_from_mm: r.cross_from_mm, cross_to_mm: r.cross_to_mm,
                        loading_ratio: r.loading_ratio, porosity: r.porosity}]->(a)
               CREATE (cr)-[:CUT_INTO {lane: r.lane, meter_from: r.meter_from, meter_to: r.meter_to}]->(k)
               CREATE (a)-[:WOUND_INTO]->(cell), (k)-[:WOUND_INTO]->(cell)""",
            rows,
        )
        _batched(
            s,
            """UNWIND $rows AS r
               MATCH (cell:Cell {serial: r.serial})
               MATCH (wnd:Equipment {equipment_id: r.winder}), (ws:Equipment {equipment_id: r.weld_station})
               CREATE (cell)-[:WOUND_ON]->(wnd), (cell)-[:WELDED_AT]->(ws)
               CREATE (cell)-[:INSPECTED_BY]->(:CTInspection {inspection_id: r.serial + '-CT',
                   overhang_median_mm: r.ct_overhang_median_mm, overhang_min_mm: r.ct_overhang_min_mm,
                   alignment_mm: r.ct_alignment_mm, scanned_at: datetime(r.ct_scanned_at),
                   pass: r.ct_overhang_min_mm >= $ovh})
               CREATE (cell)-[:TESTED_BY]->(:EOLTest {test_id: r.serial + '-EOL', capacity_ah: r.eol_capacity_ah,
                   dcir_mohm: r.eol_dcir_mohm, dt_fast_charge_c: r.eol_dt_fc_c, result: r.eol_result,
                   tested_at: datetime(r.eol_tested_at)})""".replace("$ovh", str(SPEC_OVERHANG_MIN_MM)),
            rows,
        )
        s.run(
            """MERGE (m:Model {model_key: $key})
               SET m.model_id = $id, m.version = $ver, m.kind = 'Gaussian-process surrogate of PyBaMM DFN (Chen2020) + GP discrepancy',
                   m.trained_runs = $n, m.metrics_json = $metrics, m.calibration_json = $calib""",
            key=f"{MODEL_ID}@{MODEL_VERSION}", id=MODEL_ID, ver=MODEL_VERSION, n=metrics["n_train"] + metrics["n_test"], metrics=json.dumps(metrics["outputs"]), calib=json.dumps(calib["outputs"]),
        ).consume()
        _batched(
            s,
            """UNWIND $rows AS r
               MATCH (cell:Cell {serial: r.serial}), (m:Model {model_key: $key})
               CREATE (cell)-[:PREDICTED_BY]->(p:Prediction {prediction_id: r.serial + '-P',
                   capacity_ah: r.cal_capacity_ah, dcir_mohm: r.cal_dcir_mohm, dt_fast_charge_c: r.cal_dt_fc_c,
                   physics_capacity_ah: r.pred_capacity_ah, physics_dcir_mohm: r.pred_dcir_mohm,
                   plating_margin_mv: r.pred_plating_margin_mv, plating_margin_sd_mv: r.pred_plating_margin_mv_sd,
                   plating_risk: r.plating_risk, dcir_residual_mohm: r.cal_resid_dcir_mohm,
                   dcir_ewma_mohm: r.dcir_ewma, dcir_alarm: r.dcir_alarm})-[:MADE_WITH]->(m)""".replace("$key", repr(f"{MODEL_ID}@{MODEL_VERSION}")),
            rows,
        )
        counts = s.run("MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n ORDER BY n DESC").data()
        rels = s.run("MATCH ()-[r]->() RETURN count(r) AS n").single()["n"]
    print(f"Loaded in {time.perf_counter() - t0:.0f}s: {counts}, relationships={rels}")


# ---- Named queries used by the app (and worth reading on their own) ------------------------------
QUERIES = {
    "failures_by_roll_lane": {
        "title": "Which roll lanes do failed cells come from?",
        "cypher": """MATCH (r:ElectrodeRoll {electrode: 'anode'})-[cut:CUT_INTO]->(:ElectrodeStrip)
      -[:WOUND_INTO]->(c:Cell)-[:TESTED_BY]->(t:EOLTest)
WHERE t.result <> 'PASS'
RETURN r.roll_id AS roll, cut.lane AS lane, t.result AS result,
       count(c) AS cells, min(cut.meter_from) AS from_m, max(cut.meter_to) AS to_m
ORDER BY cells DESC""",
    },
    "trace_cell": {
        "title": "Trace one cell back to its raw materials",
        "cypher": """MATCH (c:Cell {serial: $serial})<-[:WOUND_INTO]-(s:ElectrodeStrip)
      <-[cut:CUT_INTO]-(r:ElectrodeRoll)<-[:COATED_INTO]-(b:SlurryBatch)
OPTIONAL MATCH (lot:RawMaterialLot)-[:CONSUMED_IN]->(b)
OPTIONAL MATCH (c)-[:WELDED_AT]->(w:WeldStation)
OPTIONAL MATCH (c)-[:TESTED_BY]->(t:EOLTest)
OPTIONAL MATCH (c)-[:PREDICTED_BY]->(p:Prediction)
RETURN c.serial AS serial, s.electrode AS electrode, r.roll_id AS roll, b.batch_id AS batch,
       collect(DISTINCT lot.lot_id) AS lots, cut.lane AS lane, cut.meter_from AS meter_from,
       cut.porosity AS porosity, cut.loading_ratio AS loading_ratio, w.equipment_id AS weld_station,
       t.result AS result, t.capacity_ah AS capacity_ah, t.dcir_mohm AS dcir_mohm,
       p.plating_margin_mv AS plating_margin_mv, p.plating_risk AS plating_risk""",
    },
    "trace_paths": {
        "title": "The same trace, as graph paths (for drawing)",
        "cypher": """MATCH (c:Cell {serial: $serial})
MATCH p1 = (c)<-[:WOUND_INTO]-(:ElectrodeStrip)<-[:CUT_INTO]-(:ElectrodeRoll)<-[:COATED_INTO]-(b:SlurryBatch)
OPTIONAL MATCH p0 = (:RawMaterialLot)-[:CONSUMED_IN]->(b)
OPTIONAL MATCH p2 = (c)-[:WELDED_AT|INSPECTED_BY|TESTED_BY|PREDICTED_BY|WOUND_ON]->()
RETURN collect(DISTINCT p0) + collect(DISTINCT p1) + collect(DISTINCT p2) AS paths""",
    },
    "station_dcir": {
        "title": "Resistance failures and residual alarms by weld station",
        "cypher": """MATCH (w:WeldStation)<-[:WELDED_AT]-(c:Cell)-[:TESTED_BY]->(t:EOLTest),
      (c)-[:PREDICTED_BY]->(p:Prediction)
RETURN w.equipment_id AS station, count(c) AS cells,
       sum(CASE WHEN t.result = 'FAIL_DCIR' THEN 1 ELSE 0 END) AS dcir_fails,
       sum(CASE WHEN p.dcir_alarm THEN 1 ELSE 0 END) AS alarmed,
       round(avg(p.dcir_residual_mohm), 3) AS mean_residual_mohm
ORDER BY station""",
    },
    "plating_risk_by_lane": {
        "title": "Where does the virtual sensor flag plating risk?",
        "cypher": """MATCH (r:ElectrodeRoll {electrode: 'anode'})-[cut:CUT_INTO]->(:ElectrodeStrip)-[:WOUND_INTO]->(c:Cell)
      -[:PREDICTED_BY]->(p:Prediction)
RETURN r.roll_id AS roll, cut.lane AS lane, count(c) AS cells,
       sum(CASE WHEN p.plating_risk THEN 1 ELSE 0 END) AS at_risk,
       round(avg(cut.porosity), 4) AS mean_porosity, round(avg(p.plating_margin_mv), 2) AS mean_margin_mv
ORDER BY roll, lane""",
    },
    "impact_of_batch": {
        "title": "Forward trace: every cell made from one slurry batch",
        "cypher": """MATCH (b:SlurryBatch {batch_id: $batch})-[:COATED_INTO]->(r:ElectrodeRoll)-[:CUT_INTO]->(:ElectrodeStrip)
      -[:WOUND_INTO]->(c:Cell)-[:TESTED_BY]->(t:EOLTest)
RETURN r.roll_id AS roll, t.result AS result, count(c) AS cells ORDER BY roll, result""",
    },
}


def run_query(name: str, **params) -> list[dict]:
    with driver() as d, d.session() as s:
        return s.run(QUERIES[name]["cypher"], **params).data()


if __name__ == "__main__":
    load()
    for name in ("failures_by_roll_lane", "station_dcir"):
        print(f"\n-- {QUERIES[name]['title']}")
        for row in run_query(name)[:12]:
            print(row)
    print(json.dumps({"specs": dict(capacity_min=SPEC_CAPACITY_MIN_AH, dcir_max=SPEC_DCIR_MAX_MOHM, plating_min=SPEC_PLATING_MIN_MV)}))
