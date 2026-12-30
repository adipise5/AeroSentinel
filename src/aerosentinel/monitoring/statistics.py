import numpy as np
from scipy.stats import ks_2samp, wasserstein_distance

from aerosentinel.monitoring.contracts import MonitorConfig


def distribution(reference: list, current: list, config: MonitorConfig, comparisons: int) -> dict:
    ref = np.asarray([value for value in reference if value is not None], dtype=float)
    live = np.asarray([value for value in current if value is not None], dtype=float)
    result = {
        "reference_n": len(ref),
        "current_n": len(live),
        "alpha": config.ks_alpha / comparisons,
    }
    if min(len(ref), len(live)) < config.min_samples:
        return result | {"breach": None}

    low, high = np.quantile(ref, [0.25, 0.75])
    scale = max(float(high - low), config.scale_floor)
    ks = ks_2samp(ref, live, method="asymp")
    normalized = float(wasserstein_distance(ref, live) / scale)
    cuts = np.unique(np.quantile(ref, np.linspace(0, 1, config.psi_bins + 1)[1:-1]))
    edges = np.r_[-np.inf, cuts, np.inf]
    if np.ptp(ref) == 0:
        edges = np.array([-np.inf, ref[0] - scale / 2, ref[0] + scale / 2, np.inf])
    fractions = []
    for values in (ref, live):
        smoothed = np.histogram(values, edges)[0] + 0.5
        fractions.append(smoothed / smoothed.sum())
    ref_rate, live_rate = fractions
    psi = float(np.sum((live_rate - ref_rate) * np.log(live_rate / ref_rate)))
    return result | {
        "ks_statistic": float(ks.statistic),
        "ks_p": float(ks.pvalue),
        "wasserstein_iqr": normalized,
        "wasserstein_threshold": config.min_normalized_wasserstein,
        "psi": psi,
        "breach": bool(
            ks.pvalue <= result["alpha"] and normalized >= config.min_normalized_wasserstein
        ),
    }
