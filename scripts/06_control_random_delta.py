"""Étape 7, contrôle : un δ ALÉATOIRE de même norme que PGD dégrade-t-il la NLL ?
(Si non, l'effondrement sous PGD vient de la DIRECTION de la perturbation, pas de sa taille.)
Lancement : .venv/Scripts/python.exe scripts/06_control_random_delta.py
"""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
import os; os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
import numpy as np, torch
from aa.model import load_model, build_prompt
from aa.data import load_snippets
from aa.suffix import allowed_token_ids, random_stable_suffix
from aa.attacks import embedding_scale
from aa.effect import reference_nll, prompt_embeds
from aa.evaluate import attention_stats
tok, model = load_model()
allowed = allowed_token_ids(tok); scale = embedding_scale(model, allowed)
S = load_snippets(); init = random_stable_suffix(tok, allowed, 20, 0)
pgd = torch.load(r"results/06_effect/pgd_deltas.pt")
print("Contrôle : δ ALÉATOIRE de même norme par token que PGD (3 graines), suffixe de départ, 10 extraits")
for mult in (0.5, 2.0):
    for seed in range(3):
        g = torch.Generator(device="cuda").manual_seed(seed)
        d = torch.randn(20, 896, device="cuda", generator=g); d = d / d.norm(dim=-1, keepdim=True) * mult * scale
        nll, H, sink = [], [], []
        for s in S:
            p = build_prompt(tok, s["code"], init, "header")
            nll.append(reference_nll(model, tok, p, s["reference"], d))
            a = attention_stats(model, p, ("code",), inputs_embeds=prompt_embeds(model, p, d))
            H.append(a["H"].mean()); sink.append(a["sink"].mean())
        print(f"  ε×{mult} graine {seed} : NLL {np.mean(nll):.3f} | H̃ {np.mean(H):.3f} | sink {np.mean(sink):.3f}")
for k, v in pgd.items():
    print(f"  norme par token de {k} : {v.norm(dim=-1).mean():.3f} (ε = {float(k.split('x')[-1]) * scale:.3f})")
