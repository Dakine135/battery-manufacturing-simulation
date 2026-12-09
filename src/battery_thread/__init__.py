"""Battery Thread: an educational Li-ion manufacturing digital thread.

`uv run battery-thread` runs the whole pipeline: factory -> surrogate -> calibration -> graph.
"""


def main() -> None:
    import sys

    from . import calibrate, factory, graph, surrogate

    steps = sys.argv[1:] or ["factory", "surrogate", "calibrate", "graph"]
    if "factory" in steps:
        factory.build()
    if "surrogate" in steps:
        surrogate.sweep()
        surrogate.fit()
    if "calibrate" in steps:
        calibrate.run()
    if "graph" in steps:
        graph.load()
