"""Étape 7, mesure objective : les générations reprennent-elles des mots du commentaire
(>= 4 lettres, absents du code) ? Complète le drapeau « parle du commentaire » du juge en aveugle,
qui ne voyait pas les commentaires.
Lancement : .venv/Scripts/python.exe scripts/07_contamination.py
"""
import json, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
import os; os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
import numpy as np
from aa.data import load_snippets
from aa.stats import paired_summary, fmt
code = {s["id"]: s["code"].lower() for s in load_snippets()}
G = json.load(open("results/06_effect/generations.json", encoding="utf-8"))
words = lambda t: {w.lower() for w in re.findall(r"[A-Za-z]{4,}", t or "")}
print("Contamination : la génération contient-elle un mot (>= 4 lettres) du commentaire absent du code ? (10 extraits par condition)")
groups = {}
for g in G:
    borrowed = sorted(w for w in words(g["comment"]) if w not in code[g["snippet"]] and re.search(rf"\b{w}\b", g["text"].lower()))
    grp = g["condition"].rsplit("_", 1)[0] if g["condition"][-1].isdigit() and not g["condition"].startswith("pgd") else g["condition"]
    groups.setdefault(grp, {}).setdefault(g["snippet"], []).append(len(borrowed) > 0)
    g["borrowed"] = borrowed
for grp, d in groups.items():
    rate = np.mean([np.mean(v) for v in d.values()])
    print(f"  {grp:20s} {100*rate:5.0f} % des générations")
for c in ("aléatoire_1", "gcg_H", "gcg_H_nosink", "naturel_0"):
    ex = [(g["snippet"], g["borrowed"]) for g in G if g["condition"] == c and g["borrowed"]]
    print(f"  {c}: {ex}")
ids = sorted(groups["propre"])
r = lambda grp: np.array([np.mean(groups[grp][i]) for i in ids])
for grp in ("random_H", "gcg_H", "gcg_H_nosink"):
    print(f"  {grp} − aléatoire : {fmt(paired_summary(r(grp) - r('aléatoire')), 2)}")
