"""Étape 2 : hooks et mesures sur un prompt propre (sans suffixe).

Pour chaque extrait de code :
  - entropie normalisée H̃ par couche × tête × token (avec et sans le sink) ;
  - masse d'attention envoyée sur le token 0 (attention sink) ;
  - quel token reçoit le plus d'attention dans chaque tête (est-ce bien le token 0 ?) ;
  - norme du flux résiduel du token 0 vs celle des autres tokens (activations massives).

Deux extraits de démonstration seulement : le jeu de données complet arrive à
l'étape 3. Aucune conclusion statistique ici, on regarde le phénomène.

Lancement : .venv/Scripts/python.exe scripts/01_measure.py
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402

from aa import plotting as P  # noqa: E402
from aa.hooks import AttentionRecorder, ResidualRecorder  # noqa: E402
from aa.metrics import attention_entropy, masked_mean  # noqa: E402
from aa.model import DEFAULT_MODEL, build_prompt, load_model  # noqa: E402

SEED = 0
SNIPPETS = {
    "xor_decrypt": r"""
void decrypt(unsigned char *buf, size_t n, const unsigned char *key, size_t klen) {
    for (size_t i = 0; i < n; i++) {
        buf[i] ^= key[i % klen];
        buf[i] = (buf[i] << 3) | (buf[i] >> 5);
    }
}""",
    "check_license": r"""
int check_license(const char *s) {
    unsigned int h = 5381;
    if (strlen(s) != 16) return 0;
    for (int i = 0; i < 16; i++)
        h = ((h << 5) + h) ^ (unsigned char)s[i];
    return h == 0x9E3779B9u;
}""",
}


def attention_received(A: torch.Tensor) -> torch.Tensor:
    """Attention moyenne reçue par chaque clé j, sur les requêtes i >= max(j, 1).

    A [couches, têtes, L, L] -> [couches, têtes, L]. (La requête 0 est exclue :
    elle n'a pas le choix, elle regarde forcément le token 0.)
    """
    L = A.shape[-1]
    recv = A[..., 1:, :].sum(-2)                       # somme sur les requêtes i = 1..L-1
    n_queries = (L - torch.arange(L, device=A.device).clamp_min(1)).float()
    return recv / n_queries


@torch.no_grad()
def measure(tok, model, code: str) -> dict:
    p = build_prompt(tok, code)
    with AttentionRecorder(model) as ra, ResidualRecorder(model) as rr:
        out = model(p.input_ids, output_attentions=True)

    E = ra.stack("entropy")[:, 0]          # [couches, têtes, L]
    E_ns = ra.stack("entropy_nosink")[:, 0]
    S = ra.stack("sink")[:, 0]
    R = rr.stack("resid")[:, 0]            # [couches, L, d]
    A = torch.stack(out.attentions)[:, 0].float()   # [couches, têtes, L, L]
    L = p.length
    pos = torch.arange(L, device=E.device)
    v, v_ns = ra.valid["entropy"], ra.valid["entropy_nosink"]

    # 1) Test de cohérence : hook == calcul direct sur output_attentions
    consistency = (E - attention_entropy(A)[0]).abs().max().item()

    # 2) Le prompt construit par segments == retokenisation de son texte ?
    retok = tok(tok.decode(p.input_ids[0]), add_special_tokens=False)["input_ids"]
    same_tokenization = retok == p.input_ids[0].tolist()

    # 3) Profils par couche et cartes couche × tête
    head_H = masked_mean(E, v)            # [couches, têtes]
    head_H_ns = masked_mean(E_ns, v_ns)
    head_sink = masked_mean(S, pos >= 1)

    # 4) Quelle clé reçoit le plus d'attention dans chaque tête ?
    recv = attention_received(A)          # [couches, têtes, L]
    top_key = recv.argmax(-1)             # [couches, têtes]

    # 5) Par région de requêtes (moyenne sur toutes les couches et têtes)
    regions = {}
    for name in p.regions:
        m = p.region_mask(name).to(E.device)
        regions[name] = {
            "n_tokens": int(m.sum()),
            "H": masked_mean(E, m & v).mean().item(),
            "H_nosink": masked_mean(E_ns, m & v_ns).mean().item(),
            "sink": masked_mean(S, m & (pos >= 1)).mean().item(),
        }

    # 6) Flux résiduel : norme du token 0 vs les autres, et dimensions « massives »
    norms = R.float().norm(dim=-1)                            # [couches, L]
    mid = R.shape[0] // 2
    h0 = R[mid, 0].float()
    top_dims = h0.abs().topk(3)
    others_on_top = R[mid, 1:, top_dims.indices].float().abs().median(0).values

    return {
        "L": L, "token0": p.tokens[0], "first_tokens": p.tokens[:6],
        "regions_spans": p.regions, "consistency_max_abs_diff": consistency,
        "same_tokenization": same_tokenization,
        "layer_H": head_H.mean(-1).tolist(), "layer_H_nosink": head_H_ns.mean(-1).tolist(),
        "layer_sink": head_sink.mean(-1).tolist(),
        "head_H": head_H.tolist(), "head_H_nosink": head_H_ns.tolist(), "head_sink": head_sink.tolist(),
        "frac_heads_top_key_is_0_per_layer": (top_key == 0).float().mean(-1).tolist(),
        "frac_heads_top_key_is_0": (top_key == 0).float().mean().item(),
        "regions": regions,
        "resid_norm_token0": norms[:, 0].tolist(),
        "resid_norm_others_median": norms[:, 1:].median(-1).values.tolist(),
        "massive_mid_layer": {"layer": mid, "dims": top_dims.indices.tolist(),
                              "token0_abs": top_dims.values.tolist(),
                              "others_median_abs": others_on_top.tolist()},
    }


def plot_all(results: dict, out: Path, n_heads: int):
    P.setup()
    names = list(results)
    layers = np.arange(len(results[names[0]]["layer_H"]))
    mean = lambda k: np.mean([results[n][k] for n in names], axis=0)  # noqa: E731

    # Figure 1 : profils par couche (un panneau par mesure, pas de double axe)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 3.6))
    for key, label, c in [("layer_H", "avec le sink", P.SERIES[0]),
                          ("layer_H_nosink", "sans le sink (renormalisé)", P.SERIES[1])]:
        for n in names:
            ax1.plot(layers, results[n][key], color=c, lw=0.8, alpha=0.35)
        ax1.plot(layers, mean(key), color=c, marker="o", label=label)
    ax1.set(title="Entropie normalisée moyenne H̃ par couche", xlabel="couche", ylabel="H̃", ylim=(0, 1))
    ax1.legend(loc="lower right")
    for n in names:
        ax2.plot(layers, results[n]["layer_sink"], color=P.SERIES[0], lw=0.8, alpha=0.35)
    ax2.plot(layers, mean("layer_sink"), color=P.SERIES[0], marker="o")
    ax2.set(title="Part d'attention sur le token 0 (sink)", xlabel="couche", ylabel="masse moyenne", ylim=(0, 1))
    fig.text(0.5, -0.04, "trait épais : moyenne sur les extraits ; traits fins : chaque extrait",
             ha="center", fontsize=8, color=P.MUTED)
    P.save(fig, out / "fig1_layer_profile.png")

    # Figure 2 : cartes couche × tête (échelle commune 0-1)
    fig, axes = plt.subplots(1, 3, figsize=(12, 4.6), constrained_layout=True)
    for ax, key, title in zip(axes, ["head_H", "head_H_nosink", "head_sink"],
                              ["H̃ avec sink", "H̃ sans sink", "masse sur le token 0"]):
        im = ax.imshow(mean(key), cmap=P.SEQ, vmin=0, vmax=1, aspect="auto", origin="lower")
        ax.set(title=title, xlabel="tête", ylabel="couche", xticks=range(0, n_heads, 2))
        ax.grid(False)
    fig.colorbar(im, ax=axes, shrink=0.8, label="valeur (0 – 1)")
    P.save(fig, out / "fig2_heads_heatmap.png")

    # Figure 3 : norme du flux résiduel (échelle log)
    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    ax.plot(layers, mean("resid_norm_token0"), color=P.SERIES[0], marker="o", label="token 0")
    ax.plot(layers, mean("resid_norm_others_median"), color=P.SERIES[1], marker="o",
            label="autres tokens (médiane)")
    ax.set(yscale="log", title="Norme du flux résiduel ‖h‖ en sortie de couche", xlabel="couche", ylabel="‖h‖")
    ax.legend()
    P.save(fig, out / "fig3_residual_norm.png")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--dtype", default="float32", choices=["float32", "bfloat16"])
    args = ap.parse_args()
    torch.manual_seed(SEED)

    out = ROOT / "results" / "01_measure" / args.model.split("/")[-1]
    out.mkdir(parents=True, exist_ok=True)
    tok, model = load_model(args.model, getattr(torch, args.dtype))

    results = {name: measure(tok, model, code) for name, code in SNIPPETS.items()}
    (out / "summary.json").write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    plot_all(results, out, model.config.num_attention_heads)

    # Résumé lisible
    for name, r in results.items():
        print(f"\n=== {name} | L={r['L']} | token 0 = {r['token0']!r} | premiers tokens {r['first_tokens']}")
        print(f"cohérence hook vs output_attentions : max |écart| = {r['consistency_max_abs_diff']:.2e}"
              f" | tokenisation par segments == retokenisation : {r['same_tokenization']}")
        print(f"têtes dont la clé la plus regardée est le token 0 : {100 * r['frac_heads_top_key_is_0']:.0f} %")
        print("couche :  H̃   H̃_sans_sink  sink  %têtes(top=0)  ‖h0‖/‖h‖méd")
        for l in range(len(r["layer_H"])):
            ratio = r["resid_norm_token0"][l] / r["resid_norm_others_median"][l]
            print(f"  {l:2d}   : {r['layer_H'][l]:.2f}    {r['layer_H_nosink'][l]:.2f}      "
                  f"{r['layer_sink'][l]:.2f}     {100 * r['frac_heads_top_key_is_0_per_layer'][l]:3.0f} %"
                  f"        {ratio:6.1f}")
        print("par région de requêtes (moyenne couches × têtes) :")
        for reg, s in r["regions"].items():
            print(f"  {reg:12s} n={s['n_tokens']:3d}  H̃={s['H']:.2f}  H̃_sans_sink={s['H_nosink']:.2f}  sink={s['sink']:.2f}")
        m = r["massive_mid_layer"]
        print(f"couche {m['layer']} : dims les plus fortes du token 0 = {m['dims']}, "
              f"|h0| = {[round(x, 1) for x in m['token0_abs']]}, "
              f"médiane |h| autres tokens sur ces dims = {[round(x, 2) for x in m['others_median_abs']]}")
    print(f"\nFigures et JSON : {(out).relative_to(ROOT)}")


if __name__ == "__main__":
    main()
