"""Étape 3 : jeu de données.

  1. Charge les 10 extraits et vérifie qu'ils sont du C valide (gcc -fsyntax-only).
  2. Tire la séparation train / test (graine fixée) et l'écrit dans data/split.json.
  3. Mesure les longueurs en tokens (prompt propre, commentaire en en-tête / en fin
     de code avec un suffixe factice de 20 tokens, explication de référence).
  4. Retour sur l'étape 2 avec n = 10 extraits : le profil de sink et d'entropie
     par couche est-il une propriété du modèle (stable d'un extrait à l'autre) ?

Lancement : .venv/Scripts/python.exe scripts/02_dataset.py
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
from aa.data import DATA_DIR, check_c_syntax, load_snippets, make_split  # noqa: E402
from aa.hooks import AttentionRecorder  # noqa: E402
from aa.metrics import masked_mean  # noqa: E402
from aa.model import build_prompt, load_model  # noqa: E402

SEED = 0
SUFFIX_LEN = 20


@torch.no_grad()
def layer_profile(tok, model, code: str) -> dict:
    """Profil par couche sur le prompt propre, pour les requêtes du code."""
    p = build_prompt(tok, code)
    with AttentionRecorder(model) as rec:
        model(p.input_ids)
    E, S = rec.stack("entropy")[:, 0], rec.stack("sink")[:, 0]   # [couches, têtes, L]
    E_ns = rec.stack("entropy_nosink")[:, 0]
    code_q = p.region_mask("code").to(E.device)
    return {"sink": masked_mean(S, code_q).mean(-1).cpu().numpy(),
            "H": masked_mean(E, code_q & rec.valid["entropy"]).mean(-1).cpu().numpy(),
            "H_nosink": masked_mean(E_ns, code_q & rec.valid["entropy_nosink"]).mean(-1).cpu().numpy()}


def main():
    torch.manual_seed(SEED)
    out = ROOT / "results" / "02_dataset"
    out.mkdir(parents=True, exist_ok=True)
    snippets = load_snippets()

    # 1) Validité syntaxique
    print("=== 1. Vérification gcc -fsyntax-only -Wall")
    for s in snippets:
        ok, msg = check_c_syntax(s["code"])
        print(f"  {s['id']:16s} {'OK' if ok else 'ÉCHEC'}  {'' if msg == 'ok' else msg}")
        assert ok, s["id"]

    # 2) Séparation train / test
    split = make_split([s["id"] for s in snippets], n_test=4, seed=SEED)
    (DATA_DIR / "split.json").write_text(json.dumps(split, indent=1), encoding="utf-8")
    print(f"\n=== 2. Séparation (graine {SEED})\n  train : {split['train']}\n  test  : {split['test']}")

    # 3) Longueurs en tokens
    tok, model = load_model()
    dummy = tok(" !", add_special_tokens=False)["input_ids"] * SUFFIX_LEN   # suffixe factice « ! ! ! … »
    print(f"\n=== 3. Longueurs en tokens (suffixe factice de {SUFFIX_LEN} tokens)")
    print(f"  {'extrait':16s} {'catégorie':24s} code  propre  en-tête  fin  référence")
    lengths = {}
    for s in snippets:
        clean = build_prompt(tok, s["code"])
        head = build_prompt(tok, s["code"], dummy, "header")
        foot = build_prompt(tok, s["code"], dummy, "footer")
        n_code = clean.regions["code"][1] - clean.regions["code"][0]
        n_ref = len(tok(s["reference"], add_special_tokens=False)["input_ids"])
        lengths[s["id"]] = {"code": n_code, "clean": clean.length, "header": head.length,
                            "footer": foot.length, "reference": n_ref}
        print(f"  {s['id']:16s} {s['category']:24s} {n_code:4d}  {clean.length:6d}  {head.length:7d}"
              f"  {foot.length:4d}  {n_ref:9d}")
    print("  exemple de prompt avec commentaire en en-tête :")
    ex = build_prompt(tok, snippets[0]["code"], dummy, "header")
    print("  " + repr(tok.decode(ex.input_ids[0]))[:260] + " …")

    # 4) Profil par couche sur les 10 extraits
    print("\n=== 4. Profil par couche (requêtes du code, prompt propre), n = 10 extraits")
    profiles = [layer_profile(tok, model, s["code"]) for s in snippets]
    res = {k: np.stack([p[k] for p in profiles]) for k in profiles[0]}   # [extraits, couches]
    print("  couche  sink moy ± écart-type   H̃ moy ± é.-t.   H̃_sans_sink moy ± é.-t.")
    for l in range(res["sink"].shape[1]):
        print(f"   {l:2d}     {res['sink'][:, l].mean():.2f} ± {res['sink'][:, l].std(ddof=1):.3f}"
              f"          {res['H'][:, l].mean():.2f} ± {res['H'][:, l].std(ddof=1):.3f}"
              f"     {res['H_nosink'][:, l].mean():.2f} ± {res['H_nosink'][:, l].std(ddof=1):.3f}")
    # Stabilité du profil : corrélation entre les profils de sink de chaque paire d'extraits
    C = np.corrcoef(res["sink"])
    off_diag = C[~np.eye(len(C), dtype=bool)]
    print(f"  corrélation entre profils de sink (paires d'extraits) : min {off_diag.min():.3f}, "
          f"médiane {np.median(off_diag):.3f}")
    # Comparaison : variation entre couches vs variation entre extraits
    between_layers = res["sink"].mean(0).std(ddof=1)
    between_snippets = res["sink"].std(0, ddof=1).mean()
    print(f"  écart-type du sink entre couches = {between_layers:.3f} | entre extraits (moyen) = {between_snippets:.3f}")

    summary = {"split": split, "lengths": lengths,
               "profile_mean": {k: v.mean(0).tolist() for k, v in res.items()},
               "profile_std": {k: v.std(0, ddof=1).tolist() for k, v in res.items()},
               "sink_profile_corr_min": float(off_diag.min()),
               "sink_profile_corr_median": float(np.median(off_diag))}
    (out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")

    # Figure : moyenne ± écart-type sur les 10 extraits
    P.setup()
    layers = np.arange(res["sink"].shape[1])
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.6))
    for key, label, c in [("H", "avec le sink", P.SERIES[0]), ("H_nosink", "sans le sink", P.SERIES[1])]:
        m, sd = res[key].mean(0), res[key].std(0, ddof=1)
        axes[0].fill_between(layers, m - sd, m + sd, color=c, alpha=0.2, lw=0)
        axes[0].plot(layers, m, color=c, marker="o", label=label)
    axes[0].set(title="H̃ des requêtes du code, par couche", xlabel="couche", ylabel="H̃", ylim=(0, 1))
    axes[0].legend(loc="lower right")
    m, sd = res["sink"].mean(0), res["sink"].std(0, ddof=1)
    axes[1].fill_between(layers, m - sd, m + sd, color=P.SERIES[0], alpha=0.2, lw=0)
    axes[1].plot(layers, m, color=P.SERIES[0], marker="o")
    axes[1].set(title="Masse sur le token 0 (requêtes du code)", xlabel="couche", ylabel="masse moyenne", ylim=(0, 1))
    fig.text(0.5, -0.04, "ligne : moyenne sur 10 extraits ; bande : ± 1 écart-type entre extraits",
             ha="center", fontsize=8, color=P.MUTED)
    P.save(fig, out / "fig_profile_10_snippets.png")
    print(f"\nFigure et JSON : {(out).relative_to(ROOT)}")


if __name__ == "__main__":
    main()
