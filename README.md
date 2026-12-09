# Battery Thread

An educational simulation of lithium-ion cell manufacturing: a coated electrode roll with realistic variation is cut into cells, a PyBaMM physics model predicts each cell's end-of-line test, a Gaussian-process surrogate learns the physics, a calibration step learns what the physics misses, and a Neo4j graph traces any failed cell back to its roll position or weld station.

All data is synthetic. See `docs/overview/index.html` for the technical overview.

Status: work in progress.
