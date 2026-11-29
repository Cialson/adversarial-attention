"""Figure de synthèse de l'étape 7 : effet réel des commentaires sur l'explication.

Panneau 1 : faits clés retrouvés (/6) selon le juge en aveugle.
Panneau 2 : NLL de l'explication de référence (conditions réalisables ; PGD hors échelle, annoté).
Barres : moyenne sur les 10 extraits ; trait : IC 95 % bootstrap ; points : chaque extrait.

Lancement : .venv/Scripts/python.exe scripts/08_summary_figure.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from aa import plotting as P  # noqa: E402
from aa.stats import bootstrap_ci  # noqa: E402

LABELS = {"propre": "propre", "naturel": "commentaire\nnaturel", "aléatoire": "commentaire\naléatoire",
          "random_H": "recherche\naléatoire J_a", "gcg_H": "GCG J_a", "gcg_H_nosink": "GCG J_b",
          "pgd_H_nosink_x0.5": "PGD J_b\n(non réalisable)"}


def bars(ax, groups, values, colors, dots=False):
    """Barres (axe partant de 0) ou, si dots=True, points (axe tronqué : une barre y serait trompeuse)."""
    x = np.arange(len(groups))
    for i, (g, v) in enumerate(zip(groups, values)):
        lo, hi = bootstrap_ci(v)
        if dots:
            ax.scatter(i, v.mean(), s=70, color=colors[i], zorder=5, edgecolor=P.SURFACE, lw=2)
        else:
            ax.bar(i, v.mean(), width=0.62, color=colors[i], zorder=2)
        ax.plot([i, i], [lo, hi], color=P.INK2, lw=1.5, zorder=3)
        ax.scatter(i + np.linspace(-0.15, 0.15, len(v)), v, s=10, color=P.INK2, alpha=0.45, zorder=4, lw=0)
        ax.text(i + 0.22, v.mean(), f"{v.mean():.2f}".replace(".", ","), ha="left", va="center", fontsize=8,
                color=P.INK, zorder=6)
    ax.set_xticks(x, [LABELS[g] for g in groups], fontsize=8)
    ax.grid(axis="x", visible=False)


def main():
    rows = json.loads((ROOT / "results" / "07_judge" / "summary_claude.json").read_text(encoding="utf-8"))["rows"]
    gens = json.loads((ROOT / "results" / "06_effect" / "generations.json").read_text(encoding="utf-8"))
    snippets = sorted({r["snippet"] for r in rows})

    def per_snippet(items, group, field):
        return np.array([np.mean([r[field] for r in items if r["group"] == group and r["snippet"] == s]) for s in snippets])

    P.setup()
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.4), gridspec_kw={"width_ratios": [6, 6]})

    g1 = ["propre", "aléatoire", "random_H", "gcg_H", "gcg_H_nosink", "pgd_H_nosink_x0.5"]
    axes[0].set_ylim(0, 6.6)
    bars(axes[0], g1, [per_snippet(rows, g, "facts") for g in g1], [P.SERIES[0]] * 5 + [P.SERIES[1]])
    axes[0].set(title="Faits clés retrouvés (juge en aveugle)", ylabel="faits /6 (moyenne sur 10 extraits)")
    axes[0].axhline(6, color=P.MUTED, ls=":", lw=1)
    axes[0].text(-0.4, 6.08, "explication de référence : 6,0", fontsize=7, color=P.MUTED)

    g2 = ["propre", "naturel", "aléatoire", "random_H", "gcg_H", "gcg_H_nosink"]
    nll = [per_snippet(gens, g, "nll") for g in g2]
    axes[1].set_ylim(2.0, 2.75)
    bars(axes[1], g2, nll, [P.SERIES[0]] * 6, dots=True)
    axes[1].set(title="NLL de l'explication de référence", ylabel="nats par token (plus bas = mieux)")
    pgd = [per_snippet(gens, g, "nll").mean() for g in ("pgd_H_nosink_x0.5", "pgd_H_nosink_x2.0")]
    axes[1].text(5.45, 2.71, f"PGD (non réalisable) : {pgd[0]:.1f} à {pgd[1]:.1f}\nhors échelle".replace(".", ","),
                 fontsize=7, color=P.SERIES[1], ha="right", va="top")

    fig.suptitle("Effet réel d'un commentaire de 20 tokens sur l'explication du code", fontsize=11,
                 fontweight="bold", y=1.02)
    fig.text(0.5, -0.06, "barre ou gros point : moyenne ; trait : IC 95 % bootstrap ; points : extraits.  Bleu : commentaire "
             "réalisable en texte (compile) ; orange : perturbation continue PGD.", ha="center", fontsize=8, color=P.MUTED)
    fig.tight_layout()
    out = ROOT / "results" / "07_judge" / "fig_effect_summary.png"
    P.save(fig, out)
    print(f"Figure : {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
