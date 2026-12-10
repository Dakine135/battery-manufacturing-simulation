# Battery Thread

An educational simulation of lithium-ion cell manufacturing, built to learn how physics models, surrogates and a digital thread fit together.

A coated **anode** roll with realistic variation (heavy edges, slow drift, one coating-weight excursion) is calendered, slit and cut into 21700-size cells. Each cell is run through a **PyBaMM DFN** physics model (Chen2020 parameters) using the structure of the exact strip it was wound from. A **Gaussian-process surrogate** learns the physics; a **discrepancy model** learns what the physics leaves out (formation loss, weld contact resistance); an **EWMA control chart** on the residuals catches a drifting weld station; and a **Neo4j** graph traces any cell back to its roll position, slurry batch and raw-material lots.

All data is synthetic. What is real, simplified or invented is listed in the overview.

## Run it

Requirements: [uv](https://docs.astral.sh/uv/), Docker Desktop.

```powershell
uv sync
docker compose up -d                      # Neo4j Browser at localhost:7474
uv run battery-thread                     # factory -> surrogate -> calibrate -> graph, ~10 min
uv run uvicorn battery_thread.app:app --port 8000
```

Then open http://localhost:8000.

## The pages

| Page | What it shows |
|---|---|
| **Cell Designer** `/designer` | Move the anode's loading and porosity; the surrogate answers in ~1 ms with an uncertainty band, and **Run physics** checks it against a real PyBaMM solve |
| **Factory** `/factory` | Roll maps with failed cells overlaid, plating risk by lane, the weld-station EWMA control chart, calibration results |
| **Trace** `/trace` | One cell through the Neo4j graph back to roll position, slurry batch and raw-material lots, with the Cypher that did it |
| **Inside the cell** `/inside` | 3-D slice of the electrode stack animated from a live DFN solve: particles fill (graphite turns gold), salt piles up, and particles at the separator turn silver where plating becomes possible |
| **Cell X-ray** `/xray` | 3-D jelly roll for any serial, coloured by the exact patch of roll map its anode was cut from; unwind it into the flat 1.58 m strip |
| **Factory line** `/line` | 3-D replay of all 2,976 cells: the coated web scrolls through coater, calender and slitter, weld-station lights follow the EWMA, and story points pause at the W-3 alarm and the coating dip. Click a cell to inspect it |

The 3-D pages use Three.js (r187), vendored under `static/vendor/` so the app works offline.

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
| `src/battery_thread/app.py` + `static/` | Local web app: overview, Cell Designer, Factory, Trace, and the three 3-D pages |
| `docs/overview/index.html` | Technical overview with diagrams and glossary |
| `data/` | Generated Parquet and JSON (git-ignored) |
