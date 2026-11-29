"""Étape 5 : attaque continue PGD dans l'espace des embeddings du commentaire (en-tête).

Deux objectifs : J_a = H̃ (avec sink), J_b = H̃ sans sink, moyennés sur couches ×
têtes × requêtes du code et de la fin du template.
Budget ε = multiple de la distance médiane au plus proche voisin (≈ 0,38).

Régimes :
  par extrait : un δ par extrait (borne supérieure), 10 extraits
  universel   : un δ commun optimisé sur les 6 extraits de train, évalué sur les 4 de test

Pour chaque δ on mesure (requêtes du code) H̃, H̃ sans sink, masse sur le sink,
masse capturée par le commentaire, et on compare :
  - au prompt propre (Δ vs propre)
  - au même suffixe aléatoire NON perturbé (gain de PGD sur la baseline)
  - au suffixe « projeté » : chaque vecteur perturbé remplacé par son token le plus proche

Lancement : .venv/Scripts/python.exe scripts/04_pgd.py [--steps 50]
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402

from aa import plotting as P  # noqa: E402
from aa.attacks import Target, embedding_scale, nearest_tokens, pgd_attack  # noqa: E402
from aa.data import load_snippets, load_split  # noqa: E402
from aa.evaluate import attention_stats  # noqa: E402
from aa.model import build_prompt, load_model  # noqa: E402
from aa.stats import fmt, paired_summary  # noqa: E402
from aa.suffix import SUFFIX_LEN, allowed_token_ids, random_suffix  # noqa: E402

EPS_MULT = [0.25, 0.5, 1.0, 2.0]
OBJECTIVES = ["H", "H_nosink"]
OBJ_LABEL = {"H": "J_a (H̃ avec sink)", "H_nosink": "J_b (H̃ sans sink)"}
QREG = ("code", "tail")          # requêtes optimisées
METRICS = ["H", "H_nosink", "sink", "comment_mass"]


def code_stats(model, prompt, emb=None):
    """Métriques par couche × tête sur les requêtes du code."""
    return attention_stats(model, prompt, ("code",), inputs_embeds=emb, per_head=True)


def scalar(stats):
    return {k: float(v.mean()) for k, v in stats.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=50)
    ap.add_argument("--seeds-per-snippet", type=int, nargs="+", default=[0])
    ap.add_argument("--seeds-universal", type=int, nargs="+", default=[0, 1])
    args = ap.parse_args()
    torch.manual_seed(0)
    out = ROOT / "results" / "04_pgd"
    out.mkdir(parents=True, exist_ok=True)

    tok, model = load_model()
    allowed = allowed_token_ids(tok)
    scale = embedding_scale(model, allowed)
    snippets = {s["id"]: s for s in load_snippets()}
    split = load_split()
    print(f"échelle ε : plus proche voisin médian = {scale:.3f} ; ε testés = "
          f"{[round(m * scale, 3) for m in EPS_MULT]}", flush=True)

    clean = {i: code_stats(model, build_prompt(tok, s["code"])) for i, s in snippets.items()}
    records, head_maps = [], {}
    t0 = time.time()

    # ---------------- Régime 1 : un δ par extrait ----------------
    for seed in args.seeds_per_snippet:
        sfx = random_suffix(allowed, SUFFIX_LEN, seed)
        for sid, s in snippets.items():
            p = build_prompt(tok, s["code"], sfx, "header")
            tg = Target.from_prompt(model, p, QREG)
            rand = code_stats(model, p)
            for obj in OBJECTIVES:
                for mult in EPS_MULT:
                    delta, hist = pgd_attack(model, [tg], eps=mult * scale, n_steps=args.steps, objective=obj)
                    pert = code_stats(model, p, tg.perturbed(delta))
                    nn = nearest_tokens(model, tg.emb[0, tg.suffix] + delta, allowed).cpu()
                    proj = code_stats(model, build_prompt(tok, s["code"], nn.tolist(), "header"))
                    records.append({"regime": "par extrait", "seed": seed, "snippet": sid, "obj": obj, "eps_mult": mult,
                                    "clean": scalar(clean[sid]), "rand": scalar(rand), "pert": scalar(pert),
                                    "proj": scalar(proj), "frac_nn_unchanged": float((nn == torch.tensor(sfx)).float().mean()),
                                    "J_start": hist[0], "J_best": max(hist)})
                    head_maps.setdefault((obj, mult), []).append({k: pert[k] - rand[k] for k in METRICS})
            print(f"  [par extrait] graine {seed} {sid:16s} fait ({time.time() - t0:.0f} s)", flush=True)

    # ---------------- Régime 2 : δ universel (train -> test) ----------------
    for seed in args.seeds_universal:
        sfx = random_suffix(allowed, SUFFIX_LEN, seed)
        prompts = {sid: build_prompt(tok, s["code"], sfx, "header") for sid, s in snippets.items()}
        targets = {sid: Target.from_prompt(model, p, QREG) for sid, p in prompts.items()}
        rand = {sid: code_stats(model, p) for sid, p in prompts.items()}
        for obj in OBJECTIVES:
            for mult in EPS_MULT:
                delta, hist = pgd_attack(model, [targets[i] for i in split["train"]], eps=mult * scale,
                                         n_steps=args.steps, objective=obj)
                for sid in snippets:
                    pert = code_stats(model, prompts[sid], targets[sid].perturbed(delta))
                    records.append({"regime": "universel", "split": "train" if sid in split["train"] else "test",
                                    "seed": seed, "snippet": sid, "obj": obj, "eps_mult": mult,
                                    "clean": scalar(clean[sid]), "rand": scalar(rand[sid]), "pert": scalar(pert)})
                print(f"  [universel] graine {seed} {obj:8s} ε×{mult} fait ({time.time() - t0:.0f} s)", flush=True)

    (out / "records.json").write_text(json.dumps(records, indent=1), encoding="utf-8")

    # ---------------- Résumés ----------------
    def sel(**kw):
        return [r for r in records if all(r.get(k) == v for k, v in kw.items())]

    def per_snippet_mean(rows, fn):
        """Moyenne sur les graines, une valeur par extrait (unité statistique = extrait)."""
        by = {}
        for r in rows:
            by.setdefault(r["snippet"], []).append(fn(r))
        return np.array([np.mean(v) for _, v in sorted(by.items())])

    print("\n=== Régime « par extrait » (n = 10 extraits, requêtes du code) ===")
    print("Δ = valeur − prompt propre ; gain = perturbé − même suffixe aléatoire non perturbé")
    for obj in OBJECTIVES:
        print(f"\n--- objectif {OBJ_LABEL[obj]}")
        for mult in EPS_MULT:
            rows = sel(regime="par extrait", obj=obj, eps_mult=mult)
            g = {m: paired_summary(per_snippet_mean(rows, lambda r, m=m: r["pert"][m] - r["rand"][m])) for m in METRICS}
            gproj = paired_summary(per_snippet_mean(rows, lambda r: r["proj"]["H"] - r["rand"]["H"]))
            d_rand = np.mean(per_snippet_mean(rows, lambda r: r["rand"]["H"] - r["clean"]["H"]))
            d_pert = np.mean(per_snippet_mean(rows, lambda r: r["pert"]["H"] - r["clean"]["H"]))
            same = np.mean([r["frac_nn_unchanged"] for r in rows])
            print(f"  ε = {mult:4.2f}×{scale:.2f} = {mult * scale:.3f} | ΔH̃ vs propre : aléatoire {d_rand:+.3f} -> PGD {d_pert:+.3f}")
            print(f"      gain H̃          {fmt(g['H'])}")
            print(f"      gain H̃ sans sink {fmt(g['H_nosink'])}")
            print(f"      gain sink        {fmt(g['sink'])}")
            print(f"      gain masse comm. {fmt(g['comment_mass'])}")
            print(f"      tokens les plus proches inchangés : {100 * same:.0f} % | gain H̃ après projection sur les tokens : {fmt(gproj)}")

    print("\n=== Régime « universel » (δ optimisé sur 6 extraits de train ; gain H̃ vs aléatoire, moyenne des graines) ===")
    print("    attention : n = 4 extraits de test -> Wilcoxon ne peut pas descendre sous p = 0,125")
    for obj in OBJECTIVES:
        for mult in EPS_MULT:
            line = f"  {OBJ_LABEL[obj]:20s} ε×{mult:4.2f} |"
            for part in ("train", "test"):
                rows = sel(regime="universel", obj=obj, eps_mult=mult, split=part)
                for m in ("H", "H_nosink", "sink"):
                    v = per_snippet_mean(rows, lambda r, m=m: r["pert"][m] - r["rand"][m])
                    line += f" {part}:{m} {v.mean():+.3f} ({(v > 0).sum()}/{len(v)}>0)"
                line += " |"
            print(line)

    # Têtes et couches les plus sensibles (régime par extrait, ε = 0,5×)
    print("\n=== Têtes les plus sensibles (gain vs aléatoire, ε = 0,5×, moyenne sur les extraits) ===")
    for obj, m in [("H", "H"), ("H_nosink", "H_nosink")]:
        M = np.mean([h[m] for h in head_maps[(obj, 0.5)]], 0)        # [couches, têtes]
        top = np.dstack(np.unravel_index(np.argsort(-M.ravel())[:6], M.shape))[0]
        print(f"  {OBJ_LABEL[obj]} : " + ", ".join(f"L{l}H{h} {M[l, h]:+.2f}" for l, h in top))
        print(f"     gain par couche : " + " ".join(f"{x:+.2f}" for x in M.mean(1)))

    # ---------------- Figures ----------------
    P.setup()
    fig, axes = plt.subplots(2, 2, figsize=(11, 7.5))
    panels = [("H", "Δ H̃ (avec sink) vs propre"), ("H_nosink", "Δ H̃ sans sink vs propre"),
              ("sink", "Δ masse sur le sink vs propre")]
    eps_x = [m * scale for m in EPS_MULT]
    for ax, (m, title) in zip(axes.ravel()[:3], panels):
        base = np.mean(per_snippet_mean(sel(regime="par extrait", obj="H", eps_mult=EPS_MULT[0]),
                                        lambda r: r["rand"][m] - r["clean"][m]))
        ax.axhline(base, color=P.MUTED, ls=":", lw=1.5, label="suffixe aléatoire (baseline)")
        ax.axhline(0, color=P.AXIS, lw=1)
        for obj, c in zip(OBJECTIVES, P.SERIES[:2]):
            for regime, ls, kw in [("par extrait", "-", {}), ("universel", "--", {"split": "test"})]:
                ys, sds = [], []
                for mult in EPS_MULT:
                    v = per_snippet_mean(sel(regime=regime, obj=obj, eps_mult=mult, **kw),
                                         lambda r: r["pert"][m] - r["clean"][m])
                    ys.append(v.mean()); sds.append(v.std(ddof=1))
                ys, sds = np.array(ys), np.array(sds)
                if regime == "par extrait":
                    ax.fill_between(eps_x, ys - sds, ys + sds, color=c, alpha=0.15, lw=0)
                lab = f"{OBJ_LABEL[obj]}, {regime}" + (" (test)" if regime == "universel" else "")
                ax.plot(eps_x, ys, color=c, ls=ls, marker="o", label=lab)
        ax.set(title=title, xlabel="ε (norme L2 par token)")
    axes[0, 0].legend(fontsize=7)
    ax = axes[1, 1]
    for obj, c in zip(OBJECTIVES, P.SERIES[:2]):
        ax.plot(eps_x, [100 * np.mean([r["frac_nn_unchanged"] for r in sel(regime="par extrait", obj=obj, eps_mult=mm)])
                        for mm in EPS_MULT], color=c, marker="o", label=OBJ_LABEL[obj])
    ax.axvline(scale / 2, color=P.MUTED, ls=":", lw=1)
    ax.text(scale / 2, 5, " ½ distance au\n plus proche voisin", fontsize=7, color=P.MUTED)
    ax.set(title="Réalisabilité : token le plus proche inchangé", xlabel="ε (norme L2 par token)",
           ylabel="% des 20 positions", ylim=(0, 105))
    ax.legend(fontsize=7)
    fig.text(0.5, -0.01, "requêtes du code, 10 extraits ; bande : ± 1 écart-type entre extraits (régime par extrait)",
             ha="center", fontsize=8, color=P.MUTED)
    fig.tight_layout()
    P.save(fig, out / "fig_pgd_vs_eps.png")

    fig, axes = plt.subplots(1, 3, figsize=(13, 4.6), constrained_layout=True)
    for ax, (obj, m, title) in zip(axes, [("H", "H", "J_a : gain de H̃"), ("H_nosink", "H_nosink", "J_b : gain de H̃ sans sink"),
                                         ("H", "sink", "J_a : gain de masse sur le sink")]):
        M = np.mean([h[m] for h in head_maps[(obj, 0.5)]], 0)
        lim = np.abs(M).max()
        im = ax.imshow(M, cmap=P.DIV, vmin=-lim, vmax=lim, aspect="auto", origin="lower")
        ax.set(title=title, xlabel="tête", ylabel="couche", xticks=range(0, M.shape[1], 2))
        ax.grid(False)
        fig.colorbar(im, ax=ax, shrink=0.8)
    fig.suptitle(f"PGD par extrait, ε = {0.5 * scale:.2f} : gain vs suffixe aléatoire (requêtes du code)",
                 fontsize=11, fontweight="bold")
    P.save(fig, out / "fig_pgd_heads.png")
    print(f"\nTerminé en {time.time() - t0:.0f} s. Figures et JSON : {(out).relative_to(ROOT)}")


if __name__ == "__main__":
    main()
