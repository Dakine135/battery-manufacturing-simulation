"""Physics model: one PyBaMM DFN "end-of-line test" per cell.

The varied electrode is the ANODE (graphite-SiOx). In the Chen2020 parameter set the anode
sets usable capacity, and the anode is where lithium plating happens, so anode coating and
calendering variation drive all three symptoms we care about.

Structure inputs:
    loading_ratio   anode solid loading relative to nominal (1.00 = Chen2020 nominal)
    porosity        anode porosity after calendering (nominal 0.25)
    contact_mohm    extra tab-weld contact resistance in milliohm (the "engineering" model assumes 0)
    fc_c_rate       C-rate of the fast-charge check (factory protocol uses 1C)

Outputs:
    capacity_ah        C/5 discharge capacity, full to 2.5 V
    dcir_mohm          10 s 1C discharge pulse at 50 % SOC: (V_rest - V_10s) / I
    dt_fc_c            temperature rise during the fast-charge check, 10 % -> 80 % (lumped thermal model)
    plating_margin_mv  minimum anode surface overpotential (phi_s - phi_e) at the separator during
                       the fast-charge check. Below 0 mV, lithium plating is thermodynamically possible.
                       It cannot be measured on a production cell; it is a model-only "virtual sensor".
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import asdict, dataclass

# One thread per process: the factory runs many processes in parallel.
os.environ.setdefault("OMP_NUM_THREADS", "1")

import numpy as np
import pybamm

pybamm.set_logging_level("ERROR")
logging.getLogger("pybamm").setLevel(logging.ERROR)

# Chen2020: LG M50 21700 cylindrical cell, NMC811 cathode, graphite-SiOx anode.
_BASE = pybamm.ParameterValues("Chen2020")
NOMINAL_THICKNESS_M = _BASE["Negative electrode thickness [m]"]  # 85.2 um
NOMINAL_POROSITY = _BASE["Negative electrode porosity"]  # 0.25
_SOLID_FRACTION_NOM = 1.0 - NOMINAL_POROSITY  # Chen2020 has no separate binder fraction
STRIP_LENGTH_M = _BASE["Electrode width [m]"]  # 1.58 m: the wound electrode length of one cell
LANE_WIDTH_M = _BASE["Electrode height [m]"]  # 65 mm: the electrode height = one slit lane
HEAT_TRANSFER = 20.0  # W/m2/K, a cell in a ventilated test rack (Chen2020 default is 10)

MODEL_OPTIONS = {"thermal": "lumped", "contact resistance": "true", "heat of mixing": "false"}
FACTORY_FC_C_RATE = 1.0


@dataclass
class CellStructure:
    loading_ratio: float = 1.0
    porosity: float = NOMINAL_POROSITY
    contact_mohm: float = 0.0

    @property
    def thickness_m(self) -> float:
        """Solid volume per area is conserved: thickness = solid volume / (1 - porosity)."""
        return NOMINAL_THICKNESS_M * _SOLID_FRACTION_NOM * self.loading_ratio / (1.0 - self.porosity)


def parameter_values(s: CellStructure) -> pybamm.ParameterValues:
    pv = _BASE.copy()
    pv.update(
        {
            "Negative electrode thickness [m]": s.thickness_m,
            "Negative electrode porosity": s.porosity,
            "Negative electrode active material volume fraction": 1.0 - s.porosity,
            "Contact resistance [Ohm]": s.contact_mohm * 1e-3,
            "Total heat transfer coefficient [W.m-2.K-1]": HEAT_TRANSFER,
        }
    )
    return pv


def _sim(pv, steps, period):
    return pybamm.Simulation(
        pybamm.lithium_ion.DFN(options=MODEL_OPTIONS),
        parameter_values=pv,
        experiment=pybamm.Experiment([tuple(steps)], period=period),
        solver=pybamm.IDAKLUSolver(options={"num_threads": 1}),
    )


def run_eol_test(s: CellStructure, fc_c_rate: float = FACTORY_FC_C_RATE, curves: bool = False) -> dict:
    t0 = time.perf_counter()
    pv = parameter_values(s)

    cap_sol = _sim(pv, ["Discharge at C/5 until 2.5 V"], "2 minutes").solve(initial_soc=1.0)
    capacity = float(cap_sol["Discharge capacity [A.h]"].entries[-1])

    pulse_sol = _sim(pv, ["Rest for 1 minute", "Discharge at 1C for 10 seconds"], "1 second").solve(initial_soc=0.5)
    rest, pulse = pulse_sol.cycles[0].steps
    v0 = float(rest["Voltage [V]"].entries[-1])
    v1 = float(pulse["Voltage [V]"].entries[-1])
    dcir = (v0 - v1) / float(pulse["Current [A]"].entries[-1]) * 1e3

    # Fast-charge check: 10 % -> 80 % of nominal capacity, i.e. 0.7 / C hours (42 min at 1C).
    fc_min = 0.7 * 60.0 / fc_c_rate
    fc_sol = _sim(pv, [f"Charge at {fc_c_rate:.3f}C for {fc_min:.2f} minutes or until 4.2 V"], "15 seconds").solve(initial_soc=0.1)
    temp = fc_sol["Volume-averaged cell temperature [C]"].entries
    eta = fc_sol["Negative electrode surface potential difference at separator interface [V]"].entries

    out = dict(
        capacity_ah=capacity,
        dcir_mohm=dcir,
        dt_fc_c=float(temp.max() - temp[0]),
        plating_margin_mv=float(eta.min()) * 1e3,
        solve_s=time.perf_counter() - t0,
    )
    if curves:
        out["curves"] = {
            "discharge": {
                "t_min": (cap_sol["Time [s]"].entries / 60).round(2).tolist(),
                "v": cap_sol["Voltage [V]"].entries.round(4).tolist(),
            },
            "fast_charge": {
                "t_min": (fc_sol["Time [s]"].entries / 60).round(2).tolist(),
                "v": fc_sol["Voltage [V]"].entries.round(4).tolist(),
                "temp_c": temp.round(3).tolist(),
                "margin_mv": (eta * 1e3).round(2).tolist(),
            },
        }
    return out


def fields(s: CellStructure, c_rate: float = FACTORY_FC_C_RATE, mode: str = "charge", frames: int = 90) -> dict:
    """Spatial fields through the electrode stack over one charge or discharge, for the 3D view.

    Returns positions (um) along the stack and, per time frame, the particle stoichiometry by depth
    and radius, electrolyte concentration, reaction current and the local anode plating margin.
    """
    pv = parameter_values(s)
    if mode == "charge":
        minutes = 0.7 * 60.0 / c_rate
        step, soc0 = f"Charge at {c_rate:.3f}C for {minutes:.2f} minutes or until 4.2 V", 0.1
    else:
        step, soc0 = f"Discharge at {c_rate:.3f}C until 2.5 V", 1.0
    sim = _sim(pv, [step], "10 seconds")
    sol = sim.solve(initial_soc=soc0)
    t = sol["Time [s]"].entries
    idx = np.unique(np.linspace(0, len(t) - 1, min(frames, len(t))).round().astype(int))
    um = lambda dom: (sim.mesh[dom].nodes * 1e6).round(2).tolist()
    g = lambda name, d=4: np.round(sol[name].entries[..., idx], d)
    sto_n, sto_p = g("Negative particle stoichiometry"), g("Positive particle stoichiometry")  # (r, x, t)
    return dict(
        mode=mode,
        c_rate=c_rate,
        x_n=um("negative electrode"),
        x_s=um("separator"),
        x_p=um("positive electrode"),
        L_n=pv["Negative electrode thickness [m]"] * 1e6,
        L_s=pv["Separator thickness [m]"] * 1e6,
        L_p=pv["Positive electrode thickness [m]"] * 1e6,
        R_n=pv["Negative particle radius [m]"] * 1e6,
        R_p=pv["Positive particle radius [m]"] * 1e6,
        porosity_n=s.porosity,
        porosity_p=pv["Positive electrode porosity"],
        t_min=(t[idx] / 60).round(3).tolist(),
        voltage=g("Voltage [V]").tolist(),
        temp_c=g("Volume-averaged cell temperature [C]", 3).tolist(),
        # time-major arrays: [frame][x] and [frame][x][r]
        sto_n_surf=g("Negative particle surface stoichiometry").T.tolist(),
        sto_p_surf=g("Positive particle surface stoichiometry").T.tolist(),
        sto_n_r=np.transpose(sto_n, (2, 1, 0)).tolist(),
        sto_p_r=np.transpose(sto_p, (2, 1, 0)).tolist(),
        ce=(g("Electrolyte concentration [mol.m-3]", 1)).T.tolist(),
        j_n=g("Negative electrode interfacial current density [A.m-2]", 3).T.tolist(),
        j_p=g("Positive electrode interfacial current density [A.m-2]", 3).T.tolist(),
        margin_n_mv=(g("Negative electrode surface potential difference [V]", 5) * 1e3).round(2).T.tolist(),
    )


def run_dict(loading_ratio: float, porosity: float, contact_mohm: float = 0.0, fc_c_rate: float = FACTORY_FC_C_RATE) -> dict:
    """Picklable entry point for multiprocessing. A failed solve returns NaNs instead of raising."""
    s = CellStructure(loading_ratio, porosity, contact_mohm)
    try:
        r = run_eol_test(s, fc_c_rate)
        r["ok"] = True
    except Exception as e:  # solver failures at extreme inputs
        r = dict(capacity_ah=np.nan, dcir_mohm=np.nan, dt_fc_c=np.nan, plating_margin_mv=np.nan, solve_s=np.nan, ok=False, error=str(e)[:200])
    r.update(loading_ratio=loading_ratio, porosity=porosity, contact_mohm=contact_mohm, fc_c_rate=fc_c_rate, thickness_um=s.thickness_m * 1e6)
    return r


def run_kwargs(kw: dict) -> dict:
    return run_dict(**kw)


if __name__ == "__main__":
    for args in [(1.0, 0.25), (0.95, 0.25), (1.08, 0.21), (1.0, 0.25, 3.0)]:
        r = run_dict(*args)
        print({k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()})
