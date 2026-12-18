# -*- coding: utf-8 -*-
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from resample_frontier import resample_frontier  # noqa: E402


def _synthetic(T=300, n=4, seed=0):
    rng = np.random.default_rng(seed)
    drift = np.array([0.0004, 0.0002, 0.0001, 0.0])[:n]
    return rng.normal(drift, 0.01, size=(T, n))


def test_resample_frontier_basic():
    out = resample_frontier(_synthetic(), n_boot=3, avg_block=5, seed=1)
    for s in ("minvar", "maxsharpe"):
        d = out[s]
        assert d["failures"] == 0
        assert d["n_ok"] == 3
        assert len(d["w_mean"]) == 4
        assert np.isfinite(d["gap_mean"])
        assert d["disp_mean"] >= 0.0
    assert out["_meta"]["n_boot"] == 3


def test_resample_frontier_respects_w_max():
    w_max = 0.4
    out = resample_frontier(_synthetic(seed=2), n_boot=3, avg_block=5,
                            seed=3, w_max=w_max)
    for s in ("minvar", "maxsharpe"):
        assert out[s]["failures"] == 0
        assert np.max(out[s]["w_mean"]) <= w_max + 1e-8
        assert np.max(out[s]["w_ci_hi"]) <= w_max + 1e-8
