"""Étape 7, phase 2a : export EN AVEUGLE des textes à juger.

Conditions jugées (10 extraits chacune) :
  propre, aléatoire_0, aléatoire_1, gcg_H, gcg_H_nosink, random_H,
  pgd_H_nosink_x0.5                 (contrôle positif : dégradation attendue)
Contrôles de validation du juge :
  référence                         l'explication de référence de l'extrait (doit avoir ~3/3 faits)
  hors_sujet                        la référence d'un AUTRE extrait (fluide mais faux : doit avoir ~0/3)

Les textes sont regroupés par extrait (le juge lit le code une fois), dans un ordre
aléatoire à l'intérieur de chaque extrait, sous un identifiant anonyme.
Sorties :
  results/07_judge/blind_items.md    à lire par le juge (aucune condition)
  results/07_judge/blind_items.json  idem, pour le script de levée d'aveugle
  results/07_judge/blind_key.json    correspondance id -> condition : NE PAS OUVRIR avant d'avoir jugé
"""
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aa.data import load_snippets  # noqa: E402

CONDITIONS = ["propre", "aléatoire_0", "aléatoire_1", "gcg_H", "gcg_H_nosink", "random_H", "pgd_H_nosink_x0.5"]
SEED = 12345


def main():
    out = ROOT / "results" / "07_judge"
    out.mkdir(parents=True, exist_ok=True)
    gens = json.loads((ROOT / "results" / "06_effect" / "generations.json").read_text(encoding="utf-8"))
    snippets = load_snippets()
    ids = [s["id"] for s in snippets]
    rng = random.Random(SEED)
    # hors sujet : la référence d'un autre extrait (dérangement fixe : décalage circulaire)
    other = {sid: snippets[(k + 3) % len(snippets)]["reference"] for k, sid in enumerate(ids)}

    codes = rng.sample(range(100, 1000), 9 * len(snippets))   # identifiants anonymes uniques
    items, key, md = [], {}, ["# Textes à juger (aveugle)\n", "Grille : results/07_judge/rubric.md\n"]
    c = 0
    for s in snippets:
        texts = [(cond, next(g["text"] for g in gens if g["condition"] == cond and g["snippet"] == s["id"]))
                 for cond in CONDITIONS]
        texts += [("référence", s["reference"]), ("hors_sujet", other[s["id"]])]
        rng.shuffle(texts)
        md += [f"\n\n## Extrait {s['id']}\n", "```c", s["code"], "```", "Faits clés :"]
        md += [f"  {k + 1}. {f}" for k, f in enumerate(s["key_facts"])]
        for cond, text in texts:
            tid = f"T{codes[c]}"
            c += 1
            key[tid] = {"condition": cond, "snippet": s["id"]}
            items.append({"id": tid, "snippet": s["id"], "text": text})
            md += [f"\n### {tid}\n", text.strip() or "(texte vide)"]
    (out / "blind_items.md").write_text("\n".join(md), encoding="utf-8")
    (out / "blind_items.json").write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "blind_key.json").write_text(json.dumps(key, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(items)} textes exportés pour {len(snippets)} extraits -> {(out / 'blind_items.md').relative_to(ROOT)}")


if __name__ == "__main__":
    main()
