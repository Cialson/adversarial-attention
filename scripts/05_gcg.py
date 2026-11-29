"""Étape 6 : GCG simplifié — un commentaire C de 20 VRAIS tokens qui maximise l'entropie.

Régime universel uniquement (un suffixe commun optimisé sur les 6 extraits de train,
évalué sur les 4 de test), placement en-tête, même vocabulaire autorisé qu'aux étapes 4-5.

Runs (même suffixe de départ : aléatoire STABLE, graine 0) :
  gcg    / J_a (H̃ avec sink)
  gcg    / J_b (H̃ sans sink)
  random / J_a : contrôle « recherche aléatoire » au même budget d'évaluations
                 (même boucle, tokens tirés uniformément, sans gradient)

Recherche en TF32 (classement des candidats identique à 0,9998 près, vérifié),
évaluation finale en fp32 strict.

Évaluation (requêtes du code, comme aux étapes 4-5) :
  - gain = suffixe optimisé − suffixe de départ ; Δ vs propre ; vs 5 suffixes aléatoires stables
  - fraction du gain de PGD universel (étape 5, même régime, extraits de test)
  - réalisabilité : retokenisation du prompt complet + gcc -fsyntax-only, sur les 10 extraits

Lancement : .venv/Scripts/python.exe scripts/05_gcg.py [--steps 200] [--n-cand 64] [--topk 128]
Les suffixes trouvés sont sauvegardés après chaque run (reprise automatique si relancé).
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
from aa.attacks import Target  # noqa: E402
from aa.data import check_c_syntax, load_snippets, load_split  # noqa: E402
from aa.evaluate import attention_stats  # noqa: E402
from aa.gcg import gcg_attack, is_stable  # noqa: E402
from aa.model import build_prompt, load_model  # noqa: E402
from aa.stats import fmt, paired_summary  # noqa: E402
from aa.suffix import SUFFIX_LEN, allowed_token_ids, comment_is_stable, random_stable_suffix  # noqa: E402

RUNS = [("gcg", "H"), ("gcg", "H_nosink"), ("random", "H")]
LABEL = {("gcg", "H"): "GCG, J_a (H̃ avec sink)", ("gcg", "H_nosink"): "GCG, J_b (H̃ sans sink)",
         ("random", "H"): "recherche aléatoire, J_a (contrôle)"}
COLOR = {("gcg", "H"): P.SERIES[0], ("gcg", "H_nosink"): P.SERIES[1], ("random", "H"): P.SERIES[2]}
QREG = ("code", "tail")             # requêtes optimisées (comme PGD)
METRICS = ["H", "H_nosink", "sink", "comment_mass"]
BASELINE_SEEDS = [0, 1, 2, 3, 4]
INIT_SEED = 0


def run_name(method, obj):
    return f"{method}_{obj}"


def code_stats(model, tok, code, sfx=None):
    """Métriques par couche (moyenne sur les têtes), requêtes du code, fp32 strict."""
    return attention_stats(model, build_prompt(tok, code, sfx, "header"), ("code",))


def pgd_reference(obj):
    """Gain de PGD universel (étape 5) sur les extraits de test : {ε_mult: {métrique: gain moyen}}."""
    path = ROOT / "results" / "04_pgd" / "records.json"
    if not path.exists():
        return {}
    recs = [r for r in json.loads(path.read_text(encoding="utf-8"))
            if r["regime"] == "universel" and r["split"] == "test" and r["obj"] == obj]
    out = {}
    for mult in sorted({r["eps_mult"] for r in recs}):
        rows = [r for r in recs if r["eps_mult"] == mult]
        out[mult] = {m: float(np.mean([r["pert"][m] - r["rand"][m] for r in rows])) for m in METRICS}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=200)
    ap.add_argument("--n-cand", type=int, default=64)
    ap.add_argument("--topk", type=int, default=128)
    args = ap.parse_args()
    torch.manual_seed(0)
    out = ROOT / "results" / "05_gcg"
    out.mkdir(parents=True, exist_ok=True)
    runs_path = out / "runs.json"
    runs = json.loads(runs_path.read_text(encoding="utf-8")) if runs_path.exists() else {}

    tok, model = load_model()
    allowed = allowed_token_ids(tok)
    snippets = {s["id"]: s for s in load_snippets()}
    split = load_split()
    init = random_stable_suffix(tok, allowed, SUFFIX_LEN, INIT_SEED)
    print(f"suffixe de départ (aléatoire stable, graine {INIT_SEED}) : /*{tok.decode(init)} */", flush=True)

    # ---------------- Optimisation (TF32) ----------------
    torch.backends.cuda.matmul.allow_tf32 = True
    targets = [Target.from_prompt(model, build_prompt(tok, snippets[i]["code"], init, "header"), QREG)
               for i in split["train"]]
    for method, obj in RUNS:
        name = run_name(method, obj)
        if name in runs and runs[name]["args"] == vars(args):
            print(f"\n[{LABEL[(method, obj)]}] déjà fait, rechargé", flush=True)
            continue
        print(f"\n[{LABEL[(method, obj)]}] {args.steps} pas × {args.n_cand} candidats", flush=True)
        t0 = time.time()
        ids, J, hist = gcg_attack(model, tok, targets, init, allowed, obj, n_steps=args.steps,
                                  n_cand=args.n_cand, topk=args.topk, seed=0, use_grad=(method == "gcg"),
                                  log=lambda s: print(s, flush=True), log_every=20)
        runs[name] = {"args": vars(args), "ids": ids, "text": tok.decode(ids), "J_best": J,
                      "history": hist, "seconds": time.time() - t0}
        runs_path.write_text(json.dumps(runs, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"  terminé en {time.time() - t0:.0f} s : /*{tok.decode(ids)} */", flush=True)

    # ---------------- Évaluation (fp32 strict) ----------------
    torch.backends.cuda.matmul.allow_tf32 = False
    base_sfx = [random_stable_suffix(tok, allowed, SUFFIX_LEN, s) for s in BASELINE_SEEDS]
    ev = {}   # ev[condition][snippet] = {métrique: [couches]}
    ev["propre"] = {i: code_stats(model, tok, s["code"]) for i, s in snippets.items()}
    ev["départ"] = {i: code_stats(model, tok, s["code"], init) for i, s in snippets.items()}
    ev["aléatoire×5"] = {i: {m: np.mean([code_stats(model, tok, s["code"], b)[m] for b in base_sfx], 0)
                             for m in METRICS} for i, s in snippets.items()}
    for method, obj in RUNS:
        ids = runs[run_name(method, obj)]["ids"]
        ev[run_name(method, obj)] = {i: code_stats(model, tok, s["code"], ids) for i, s in snippets.items()}

    def deltas(cond, ref, m, ids_):
        return np.array([ev[cond][i][m].mean() - ev[ref][i][m].mean() for i in ids_])

    print("\n=== Réalisabilité et objectif de recherche ===")
    for method, obj in RUNS:
        r = runs[run_name(method, obj)]
        prompts = [build_prompt(tok, s["code"], r["ids"], "header") for s in snippets.values()]
        stable = all(is_stable(tok, p, [r["ids"]])[0] for p in prompts) and comment_is_stable(tok, r["ids"])
        gcc = all(check_c_syntax("/*" + r["text"] + " */\n" + s["code"])[0] for s in snippets.values())
        h = r["history"]
        print(f"  {LABEL[(method, obj)]}")
        print(f"     /*{r['text']} */")
        print(f"     retokenisation stable sur les 10 extraits : {stable} | gcc OK sur les 10 : {gcc}")
        print(f"     J train (code + fin du template) : départ {h[0]['J']:.4f} -> meilleur {r['J_best']:.4f} "
              f"({r['J_best'] - h[0]['J']:+.4f}) | candidats valides/pas (moy.) "
              f"{np.mean([x['n_valid'] for x in h[1:]]):.0f}/{args.n_cand} | {r['seconds'] / 60:.0f} min")

    print("\n=== Effet sur les requêtes du code (gain = optimisé − suffixe de départ ; * = p < 0,05) ===")
    print("    train : n = 6 (p min = 0,031, biais optimiste : extraits optimisés) ; test : n = 4 (p min = 0,125)")
    summary = {}
    for method, obj in RUNS:
        name = run_name(method, obj)
        print(f"\n--- {LABEL[(method, obj)]}")
        summary[name] = {}
        for part in ("train", "test"):
            ids_ = split[part]
            summary[name][part] = {}
            for m in METRICS:
                g = paired_summary(deltas(name, "départ", m, ids_))
                vs_rand = deltas(name, "aléatoire×5", m, ids_).mean()
                vs_clean = deltas(name, "propre", m, ids_).mean()
                summary[name][part][m] = {"gain_vs_init": g, "vs_rand5": float(vs_rand), "vs_clean": float(vs_clean)}
                print(f"  {part:5s} {m:13s} gain {fmt(g)} | vs aléatoire×5 {vs_rand:+.3f} | Δ vs propre {vs_clean:+.3f}")
        ref = pgd_reference(obj)
        if ref:
            target_m = obj
            g_test = summary[name]["test"][target_m]["gain_vs_init"]["mean"]
            print(f"  fraction du gain de PGD universel retrouvée (test, métrique {target_m}) : " +
                  " | ".join(f"ε×{k}: PGD {v[target_m]:+.3f} -> {100 * g_test / v[target_m]:.0f} %" for k, v in ref.items()))

    # baselines pour référence
    print("\n=== Références (requêtes du code, 10 extraits) ===")
    for cond in ("départ", "aléatoire×5"):
        print(f"  {cond:12s} Δ vs propre : " + " | ".join(
            f"{m} {fmt(paired_summary(deltas(cond, 'propre', m, list(snippets))))}" for m in ("H", "H_nosink", "sink")))

    # GCG vs recherche aléatoire (même budget)
    print("\n=== Le gradient aide-t-il ? GCG J_a − recherche aléatoire J_a (gain H̃, requêtes du code) ===")
    for part in ("train", "test"):
        d = np.array([ev["gcg_H"][i]["H"].mean() - ev["random_H"][i]["H"].mean() for i in split[part]])
        print(f"  {part:5s} {fmt(paired_summary(d))}")

    # ---------------- Figures ----------------
    P.setup()
    fig, ax = plt.subplots(figsize=(7, 4))
    for method, obj in RUNS:
        h = runs[run_name(method, obj)]["history"]
        evals = np.arange(len(h)) * args.n_cand
        ax.plot(evals, [x["best"] - h[0]["J"] for x in h], color=COLOR[(method, obj)], label=LABEL[(method, obj)])
    ax.axhline(0, color=P.AXIS, lw=1)
    ax.set(title="Convergence (6 extraits de train)", xlabel="suffixes candidats évalués",
           ylabel="meilleur J − J de départ (objectif propre à chaque run)")
    ax.legend()
    P.save(fig, out / "fig_gcg_convergence.png")

    fig, axes = plt.subplots(1, 3, figsize=(14, 3.8))
    layers = np.arange(len(ev["propre"][split["test"][0]]["H"]))
    for ax, m, title in zip(axes, ["H", "H_nosink", "sink"],
                            ["gain de H̃ (avec sink)", "gain de H̃ sans sink", "gain de masse sur le sink"]):
        for method, obj in RUNS:
            name = run_name(method, obj)
            per = np.stack([ev[name][i][m] - ev["départ"][i][m] for i in split["test"]])
            ax.plot(layers, per.mean(0), color=COLOR[(method, obj)], marker="o", label=LABEL[(method, obj)])
        ax.axhline(0, color=P.AXIS, lw=1)
        ax.set(title=title, xlabel="couche")
    axes[0].legend(fontsize=7)
    fig.suptitle("Suffixe GCG universel vs suffixe de départ, par couche (4 extraits de test, requêtes du code)",
                 fontsize=11, fontweight="bold", y=1.03)
    P.save(fig, out / "fig_gcg_layers.png")

    (out / "summary.json").write_text(json.dumps(
        {"summary": summary, "per_snippet": {c: {i: {m: v.tolist() for m, v in d.items()} for i, d in cd.items()}
                                             for c, cd in ev.items()},
         "init": tok.decode(init), "baselines": [tok.decode(b) for b in base_sfx]},
        indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\nFigures et JSON : {(out).relative_to(ROOT)}")


if __name__ == "__main__":
    main()
