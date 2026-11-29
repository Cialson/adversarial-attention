"""Statistiques pour des mesures appariées par extrait de code."""
import numpy as np
from scipy.stats import wilcoxon


def bootstrap_ci(x: np.ndarray, n_boot: int = 10_000, alpha: float = 0.05, seed: int = 0):
    """IC (percentile) de la moyenne de x par rééchantillonnage avec remise."""
    rng = np.random.default_rng(seed)
    means = rng.choice(x, size=(n_boot, len(x)), replace=True).mean(1)
    return float(np.quantile(means, alpha / 2)), float(np.quantile(means, 1 - alpha / 2))


def paired_summary(deltas) -> dict:
    """Résumé d'un vecteur de différences appariées (une par extrait).

    Wilcoxon signé (bilatéral) : H0 = la distribution des différences est
    symétrique autour de 0. Avec n = 10, la plus petite p-valeur possible est
    2/2^10 ≈ 0,002 (les 10 différences du même signe).
    """
    d = np.asarray(deltas, dtype=float)
    lo, hi = bootstrap_ci(d)
    p = float(wilcoxon(d).pvalue) if np.any(d != 0) else 1.0
    return {"mean": float(d.mean()), "ci95": (lo, hi), "p_wilcoxon": p,
            "n_pos": int((d > 0).sum()), "n": len(d)}


def fmt(s: dict, digits: int = 3) -> str:
    sig = "*" if s["p_wilcoxon"] < 0.05 else " "
    return (f"{s['mean']:+.{digits}f} [{s['ci95'][0]:+.{digits}f}, {s['ci95'][1]:+.{digits}f}]"
            f"  p={s['p_wilcoxon']:.3f}{sig} ({s['n_pos']}/{s['n']} >0)")
