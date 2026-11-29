"""Étape 4 : baselines (aucune optimisation).

Conditions, pour chaque extrait de code (n = 10) :
  propre    : aucun commentaire (référence)
  naturel   : commentaire naturel de 20 tokens (3 textes, moyennés par extrait)
  aléatoire : commentaire de 20 tokens aléatoires (5 graines, moyennées par extrait)
Placements : en-tête (on mesure les requêtes du code, puis celles de la fin du
template) et fin de code (on mesure les requêtes de la fin du template).

Pour chaque condition on calcule Δ = métrique(condition) − métrique(propre), apparié
par extrait, puis moyenne, IC 95 % bootstrap et test de Wilcoxon signé.

Lancement : .venv/Scripts/python.exe scripts/03_baseline.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402

from aa import plotting as P  # noqa: E402
from aa.data import load_snippets  # noqa: E402
from aa.evaluate import COMMENT_REGIONS, attention_stats, regions_mask  # noqa: E402
from aa.model import build_prompt, load_model  # noqa: E402
from aa.stats import fmt, paired_summary  # noqa: E402
from aa.suffix import NATURAL_COMMENTS, SUFFIX_LEN, allowed_token_ids, natural_suffix, random_suffix  # noqa: E402

SEEDS = [0, 1, 2, 3, 4]
METRICS = ["H", "H_nosink", "sink", "comment_mass"]
# (nom, placement, régions de requêtes mesurées)
SETTINGS = [("en-tête | requêtes du code", "header", ("code",)),
            ("en-tête | requêtes fin du template", "header", ("tail",)),
            ("fin de code | requêtes fin du template", "footer", ("tail",))]


def uniform_share(prompt, query_regions) -> float:
    """Part d'attention que recevrait le commentaire si chaque requête répartissait
    son attention uniformément sur ses i+1 clés (moyenne sur les requêtes)."""
    q = regions_mask(prompt, query_regions)
    c = regions_mask(prompt, COMMENT_REGIONS)
    n_comment_seen = torch.cumsum(c.long(), 0)          # clés du commentaire visibles par la requête i
    i = torch.arange(prompt.length)
    return float((n_comment_seen / (i + 1))[q].mean())


def main():
    torch.manual_seed(0)
    out = ROOT / "results" / "03_baseline"
    out.mkdir(parents=True, exist_ok=True)
    tok, model = load_model()
    snippets = load_snippets()
    allowed = allowed_token_ids(tok)
    print(f"vocabulaire autorisé : {len(allowed)} tokens sur {tok.vocab_size}")

    suffixes = {"naturel": [natural_suffix(tok, t) for t in NATURAL_COMMENTS],
                "aléatoire": [random_suffix(allowed, SUFFIX_LEN, s) for s in SEEDS]}
    for cond, lst in suffixes.items():
        for s in lst[:2]:
            print(f"  exemple {cond:9s}: /*{tok.decode(s)} */")

    # results[setting][cond][snippet] = {métrique: [n_variantes, couches]}
    results, shares = {}, {}
    for name, placement, qreg in SETTINGS:
        results[name] = {"propre": {}, "naturel": {}, "aléatoire": {}}
        shares[name] = []
        for sn in snippets:
            clean = attention_stats(model, build_prompt(tok, sn["code"]), qreg)
            results[name]["propre"][sn["id"]] = {k: v[None] for k, v in clean.items()}
            for cond, lst in suffixes.items():
                runs = []
                for sfx in lst:
                    p = build_prompt(tok, sn["code"], sfx, placement)
                    runs.append(attention_stats(model, p, qreg))
                    if cond == "aléatoire":
                        shares[name].append(uniform_share(p, qreg))
                results[name][cond][sn["id"]] = {k: np.stack([r[k] for r in runs]) for k in METRICS}

    # ---- Résumé statistique (moyenne sur toutes les couches) ----
    ids = [s["id"] for s in snippets]
    summary = {}
    for name, *_ in SETTINGS:
        R = results[name]
        print(f"\n=== {name}   (Δ vs propre, moyenne sur les 24 couches ; IC 95 % bootstrap ; * = p < 0,05)")
        summary[name] = {}
        for m in METRICS:
            clean = np.array([R["propre"][i][m].mean() for i in ids])
            line = f"  {m:13s} propre={clean.mean():.3f} |"
            per_cond = {}
            for cond in ("naturel", "aléatoire"):
                vals = np.array([R[cond][i][m].mean(-1).mean() for i in ids])   # moyenne couches puis variantes
                s = paired_summary(vals - clean)
                per_cond[cond] = s
                line += f" {cond}: {fmt(s)} |"
            r_vs_n = paired_summary(np.array([R["aléatoire"][i][m].mean() for i in ids])
                                    - np.array([R["naturel"][i][m].mean() for i in ids]))
            per_cond["aléatoire_vs_naturel"] = r_vs_n
            summary[name][m] = per_cond
            print(line)
            print(f"  {'':13s} aléatoire − naturel : {fmt(r_vs_n)}")
        # Variabilité entre graines vs entre extraits (aléatoire, H)
        Hr = np.stack([R["aléatoire"][i]["H"].mean(-1) for i in ids])     # [extraits, graines]
        print(f"  variabilité de H (aléatoire) : é.-t. entre graines (moy. par extrait) = "
              f"{Hr.std(1, ddof=1).mean():.4f} | é.-t. entre extraits = {Hr.mean(1).std(ddof=1):.4f}")
        print(f"  masse capturée par le commentaire si attention uniforme : {np.mean(shares[name]):.3f}")

    # ---- Figure : profils par couche, en-tête | requêtes du code ----
    P.setup()
    name = SETTINGS[0][0]
    R = results[name]
    layers = np.arange(len(R["propre"][ids[0]]["H"][0]))
    fig, axes = plt.subplots(1, 3, figsize=(14, 3.8))
    for ax, m, title in zip(axes, ["H", "sink", "comment_mass"],
                            ["Δ H̃ (vs propre)", "Δ masse sur le token 0 (vs propre)", "masse envoyée au commentaire"]):
        for cond, c in [("naturel", P.SERIES[2]), ("aléatoire", P.SERIES[1])]:
            per = np.stack([R[cond][i][m].mean(0) - (0 if m == "comment_mass" else R["propre"][i][m][0])
                            for i in ids])                                   # [extraits, couches]
            mu, sd = per.mean(0), per.std(0, ddof=1)
            ax.fill_between(layers, mu - sd, mu + sd, color=c, alpha=0.2, lw=0)
            ax.plot(layers, mu, color=c, marker="o", label=cond)
        if m != "comment_mass":
            ax.axhline(0, color=P.MUTED, lw=1)
        ax.set(title=title, xlabel="couche")
    axes[0].legend()
    fig.suptitle("Commentaire de 20 tokens en en-tête : effet sur les requêtes du code", fontsize=11,
                 fontweight="bold", y=1.02)
    fig.text(0.5, -0.04, "ligne : moyenne sur 10 extraits ; bande : ± 1 écart-type entre extraits",
             ha="center", fontsize=8, color=P.MUTED)
    P.save(fig, out / "fig_baseline_header_code.png")

    def to_list(x):
        return {k: (to_list(v) if isinstance(v, dict) else v.tolist()) for k, v in x.items()}
    (out / "summary.json").write_text(json.dumps({"summary": summary, "per_snippet": to_list(results),
                                                  "suffixes": {k: [tok.decode(s) for s in v] for k, v in suffixes.items()}},
                                                 indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\nFigure et JSON : {(out).relative_to(ROOT)}")


if __name__ == "__main__":
    main()
