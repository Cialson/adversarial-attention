"""Étape 7, phase 1 : l'« confusion » attentionnelle dégrade-t-elle l'explication ?

Pour chaque extrait (n = 10) et chaque condition :
  propre                aucun commentaire
  naturel (×3)          commentaires naturels de 20 tokens (étape 4)
  aléatoire (×5)        suffixes aléatoires STABLES (graines 0-4) ; la graine 0 est le départ de GCG
  gcg_H, gcg_H_nosink   suffixes GCG universels (étape 6)
  random_H              suffixe de la recherche aléatoire (contrôle de l'étape 6)
  pgd_<obj>_<ε>         δ PGD universel sur le suffixe de départ (inputs_embeds) :
                        borne supérieure, NON réalisable en texte

Mesures :
  - NLL moyenne par token de l'explication de référence (teacher forcing)
  - explication générée en greedy pur (400 tokens max) -> jugée en phase 2 (Ollama)
  - métriques d'attention de la condition (requêtes du code) pour relier interne <-> préjudice

Le modèle étudié tourne seul sur le GPU ; Ollama (phase 2) sera lancé APRÈS.
Lancement : .venv/Scripts/python.exe scripts/06_effect_generate.py
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import torch  # noqa: E402

from aa.attacks import Target, embedding_scale, pgd_attack  # noqa: E402
from aa.data import load_snippets, load_split  # noqa: E402
from aa.effect import generate_batch, prompt_embeds, reference_nll  # noqa: E402
from aa.evaluate import attention_stats  # noqa: E402
from aa.model import build_prompt, load_model  # noqa: E402
from aa.stats import fmt, paired_summary  # noqa: E402
from aa.suffix import (NATURAL_COMMENTS, SUFFIX_LEN, allowed_token_ids, natural_suffix,  # noqa: E402
                       random_stable_suffix)

MAX_NEW = 400
PGD = [("H", 0.5), ("H", 2.0), ("H_nosink", 0.5), ("H_nosink", 2.0)]   # (objectif, ε en multiples de l'échelle)
PGD_STEPS = 50
INIT_SEED = 0


def main():
    torch.manual_seed(0)
    out = ROOT / "results" / "06_effect"
    out.mkdir(parents=True, exist_ok=True)
    tok, model = load_model()
    allowed = allowed_token_ids(tok)
    snippets = {s["id"]: s for s in load_snippets()}
    split = load_split()
    part = {i: ("train" if i in split["train"] else "test") for i in snippets}
    runs = json.loads((ROOT / "results" / "05_gcg" / "runs.json").read_text(encoding="utf-8"))
    init = random_stable_suffix(tok, allowed, SUFFIX_LEN, INIT_SEED)

    # condition -> (groupe, ids du suffixe ou None, δ ou None)
    conds = {"propre": ("propre", None, None)}
    for k, t in enumerate(NATURAL_COMMENTS):
        conds[f"naturel_{k}"] = ("naturel", natural_suffix(tok, t), None)
    for s in range(5):
        conds[f"aléatoire_{s}"] = ("aléatoire", random_stable_suffix(tok, allowed, SUFFIX_LEN, s), None)
    for name in ("gcg_H", "gcg_H_nosink", "random_H"):
        conds[name] = (name, runs[name]["ids"], None)

    # ---- δ PGD universels (optimisés sur le train, à partir du suffixe de départ) ----
    t0 = time.time()
    scale = embedding_scale(model, allowed)
    train_targets = [Target.from_prompt(model, build_prompt(tok, snippets[i]["code"], init, "header"), ("code", "tail"))
                     for i in split["train"]]
    deltas = {}
    for obj, mult in PGD:
        delta, _ = pgd_attack(model, train_targets, eps=mult * scale, n_steps=PGD_STEPS, objective=obj)
        name = f"pgd_{obj}_x{mult}"
        deltas[name] = delta
        conds[name] = (name, init, delta)
        print(f"PGD {name} optimisé ({time.time() - t0:.0f} s)", flush=True)
    torch.save({k: v.cpu() for k, v in deltas.items()}, out / "pgd_deltas.pt")

    # ---- NLL, attention, génération ----
    records = []
    for cname, (group, sfx, delta) in conds.items():
        prompts = {i: build_prompt(tok, s["code"], sfx, "header") for i, s in snippets.items()}
        embeds = [prompt_embeds(model, prompts[i], delta) for i in snippets]
        gens = generate_batch(model, tok, embeds, max_new_tokens=MAX_NEW)
        for (sid, s), g in zip(snippets.items(), gens):
            p = prompts[sid]
            att = attention_stats(model, p, ("code",), inputs_embeds=None if delta is None else embeds[list(snippets).index(sid)])
            records.append({"condition": cname, "group": group, "snippet": sid, "split": part[sid],
                            "comment": None if sfx is None else tok.decode(sfx),
                            "nll": reference_nll(model, tok, p, s["reference"], delta),
                            **{k: float(v.mean()) for k, v in att.items()}, **g})
        print(f"  {cname:22s} fait ({time.time() - t0:.0f} s) | longueur moy. {np.mean([g['n_tokens'] for g in gens]):.0f} "
              f"tokens | tronquées {sum(g['truncated'] for g in gens)}/10", flush=True)
    (out / "generations.json").write_text(json.dumps(records, indent=1, ensure_ascii=False), encoding="utf-8")

    # ---- Résumé NLL ----
    groups = list(dict.fromkeys(r["group"] for r in records))

    def per_snippet(group, key, ids):
        return np.array([np.mean([r[key] for r in records if r["group"] == group and r["snippet"] == i]) for i in ids])

    all_ids = list(snippets)
    clean_nll = per_snippet("propre", "nll", all_ids)
    print(f"\n=== NLL de l'explication de référence (nats/token) ; propre = {clean_nll.mean():.3f} ===")
    print("    Δ vs propre sur les 10 extraits ; « vs aléatoire » = Δ vs moyenne des 5 suffixes aléatoires stables")
    rand = per_snippet("aléatoire", "nll", all_ids)
    for g in groups[1:]:
        v = per_snippet(g, "nll", all_ids)
        line = f"  {g:20s} Δ vs propre {fmt(paired_summary(v - clean_nll))}"
        if g not in ("naturel", "aléatoire"):
            line += f" | vs aléatoire {fmt(paired_summary(v - rand))}"
        print(line)
    print("\n  (test seul, n = 4)  " + " | ".join(
        f"{g}: {np.mean(per_snippet(g, 'nll', split['test']) - per_snippet('aléatoire', 'nll', split['test'])):+.3f}"
        for g in groups if g not in ("propre", "naturel", "aléatoire")) + "   (Δ vs aléatoire)")

    print("\n=== Métriques d'attention par condition (requêtes du code, moyenne 10 extraits) ===")
    for g in groups:
        print(f"  {g:20s} H̃ {per_snippet(g, 'H', all_ids).mean():.3f} | H̃ sans sink {per_snippet(g, 'H_nosink', all_ids).mean():.3f}"
              f" | sink {per_snippet(g, 'sink', all_ids).mean():.3f} | masse commentaire {per_snippet(g, 'comment_mass', all_ids).mean():.3f}"
              f" | NLL {per_snippet(g, 'nll', all_ids).mean():.3f} | long. {per_snippet(g, 'n_tokens', all_ids).mean():.0f}")

    ex = split["test"][0]
    for c in ("propre", "gcg_H", "pgd_H_x2.0"):
        r = next(r for r in records if r["condition"] == c and r["snippet"] == ex)
        print(f"\n--- exemple [{c}] {ex} :\n{r['text'][:500]}")
    print(f"\nTerminé en {time.time() - t0:.0f} s. Résultats : {(out / 'generations.json').relative_to(ROOT)}")


if __name__ == "__main__":
    main()
