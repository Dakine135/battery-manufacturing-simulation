# Battery Thread

An educational simulation of lithium-ion cell manufacturing, built to learn how physics models, surrogates and a digital thread fit together.

A coated **anode** roll with realistic variation (heavy edges, slow drift, one coating-weight excursion) is calendered, slit and cut into 21700-size cells. Each cell is run through a **PyBaMM DFN** physics model (Chen2020 parameters) using the structure of the exact strip it was wound from. A **Gaussian-process surrogate** learns the physics; a **discrepancy model** learns what the physics leaves out (formation loss, weld contact resistance); an **EWMA control chart** on the residuals catches a drifting weld station; and a **Neo4j** graph traces any cell back to its roll position, slurry batch and raw-material lots.

All data is synthetic. What is real, simplified or invented is listed in the overview.

## Run it

Requirements: [uv](https://docs.astral.sh/uv/), Docker Desktop.

```powershell
uv sync
docker compose up -d                      # Neo4j (localhost:7474) + NeoDash (localhost:5005)
uv run battery-thread                     # factory -> surrogate -> calibrate -> graph, ~10 min
uv run uvicorn battery_thread.app:app --port 8000
```

Then open http://localhost:8000.

Run single steps with `uv run battery-thread factory|surrogate|calibrate|graph`. Restart the web app after regenerating data.

Neo4j login: user `neo4j`, password `battery-thread-dev` (local only; set `NEO4J_PASSWORD` to change it for both Docker and the app).

## What's where

| Path | What it does |
|---|---|
| `src/battery_thread/physics.py` | One PyBaMM "end-of-line test" per cell: C/5 capacity, 10 s DC resistance pulse, 1C fast-charge check with thermal model and anode-potential (plating) proxy |
| `src/battery_thread/factory.py` | Synthetic factory: roll thickness maps, calendering, slitting, cut map, winding, welding, CT, formation, test |
| `src/battery_thread/surrogate.py` | Latin-hypercube physics sweep and Gaussian-process surrogate with held-out error |
| `src/battery_thread/calibrate.py` | Residuals, GP discrepancy model, EWMA weld-station monitoring, plating-risk virtual sensor |
| `src/battery_thread/graph.py` | Neo4j loader and the named Cypher queries |
| `src/battery_thread/app.py` + `static/` | Local web app: overview, Cell Designer, Factory, Trace |
| `docs/overview/index.html` | Technical overview with diagrams and glossary |
| `data/` | Generated Parquet and JSON (git-ignored) |
