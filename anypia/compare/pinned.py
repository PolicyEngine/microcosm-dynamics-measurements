"""Import the local calculator harness and the two pinned Python trees."""

import json
import os
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / "work"
BINARY = HERE.parent / "work/build/anypiab"
OURS = HERE / "ours"
sys.path[:0] = [str(OURS / "src"), str(HERE.parent)]
os.environ["POPULACE_DYNAMICS_PE_US_DIR"] = str(OURS / "policyengine-us")

import cases
import run_cases
from populace_dynamics.ss import benefits, statutory_aime
from populace_dynamics.ss.params import load_ssa_parameters
from populace_dynamics.track_b import gross_benefits as gross
from populace_dynamics.track_b import insured_status as coverage
from populace_dynamics.track_b import recompute
from populace_dynamics.track_b._insured_status_qc import QC_AMOUNTS

__all__ = [
    "BINARY",
    "COLAS",
    "HERE",
    "PARAMS",
    "QC_AMOUNTS",
    "WORK",
    "benefits",
    "cases",
    "coverage",
    "gross",
    "recompute",
    "run_cases",
    "statutory_aime",
]
PARAMS = load_ssa_parameters()
_history = json.loads((OURS / "tests/data/track_b/ret_history.json").read_text())
COLAS = {int(y): Fraction(v) for y, v in _history["december_cola_percent"].items()}
