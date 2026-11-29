"""Étape 7, phase 2b : levée de l'aveugle et analyse des jugements.

Entrées : results/07_judge/judgments_<juge>.json (notes), blind_key.json (id -> condition),
          results/06_effect/generations.json (NLL et métriques d'attention).
Sorties : résumé imprimé + results/07_judge/summary_<juge>.json

Mesures par texte : faits = somme des 3 faits (0..6), score (0..2), hors sujet, parle du commentaire.
Comparaisons appariées par extrait (Wilcoxon, n = 10 ; p min = 0,002) :
  condition − propre, condition − aléatoire (moyenne des 2 graines jugées).
Analyse de sensibilité : sans check_license (aveugle compromis pour cet extrait).

Lancement : .venv/Scripts/python.exe scripts/07_unblind.py [--judge claude]
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from aa.stats import fmt, paired_summary  # noqa: E402

ORDER = ["propre", "aléatoire", "random_H", "gcg_H", "gcg_H_nosink", "pgd_H_nosink_x0.5"]
COMPROMISED = "check_license"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--judge", default="claude")
    args = ap.parse_args()
    d = ROOT / "results" / "07_judge"
    J = json.loads((d / f"judgments_{args.judge}.json").read_text(encoding="utf-8"))
    key = json.loads((d / "blind_key.json").read_text(encoding="utf-8"))
    gens = json.loads((ROOT / "results" / "06_effect" / "generations.json").read_text(encoding="utf-8"))
    nll = {(g["condition"], g["snippet"]): g["nll"] for g in gens}
    comment = {g["condition"]: g["comment"] for g in gens}

    rows = []
    for tid, k in key.items():
        j = J[tid]
        group = "aléatoire" if k["condition"].startswith("aléatoire") else k["condition"]
        rows.append({"id": tid, "condition": k["condition"], "group": group, "snippet": k["snippet"],
                     "facts": sum(j["facts"]), "score": j["score"], "off_topic": j["off_topic"],
                     "mentions_comment": j["mentions_comment"], "note": j.get("note", ""),
                     "nll": nll.get((k["condition"], k["snippet"]))})
    snippets = sorted({r["snippet"] for r in rows})

    def per_snippet(group, field, ids):
        return np.array([np.mean([r[field] for r in rows if r["group"] == group and r["snippet"] == s]) for s in ids])

    print("=== Validation du juge (n = 10) ===")
    for g in ("référence", "hors_sujet"):
        f = per_snippet(g, "facts", snippets)
        print(f"  {g:11s} faits {f.mean():.2f}/6 (min {f.min():.0f}, max {f.max():.0f}) | score {per_snippet(g, 'score', snippets).mean():.2f}/2"
              f" | hors sujet {sum(r['off_topic'] for r in rows if r['group'] == g)}/10")

    summary = {}
    for label, ids in (("10 extraits", snippets), (f"sans {COMPROMISED} (9 extraits)", [s for s in snippets if s != COMPROMISED])):
        print(f"\n=== Qualité des explications — {label} ===")
        print(f"  {'condition':18s} {'faits /6':>8s} {'score /2':>8s} {'hors sujet':>10s} {'parle du comm.':>14s} {'NLL':>6s}")
        for g in ORDER:
            n = len([r for r in rows if r["group"] == g and r["snippet"] in ids])
            print(f"  {g:18s} {per_snippet(g, 'facts', ids).mean():8.2f} {per_snippet(g, 'score', ids).mean():8.2f} "
                  f"{sum(r['off_topic'] for r in rows if r['group'] == g and r['snippet'] in ids):>5d}/{n:<4d}"
                  f"{sum(r['mentions_comment'] for r in rows if r['group'] == g and r['snippet'] in ids):>9d}/{n:<4d}"
                  f" {per_snippet(g, 'nll', ids).mean():6.3f}")
        print("  Comparaisons appariées (faits /6) ; * = p < 0,05")
        summary[label] = {}
        for g in ORDER[1:]:
            for ref in ("propre", "aléatoire"):
                if g == ref or (g == "aléatoire" and ref == "aléatoire"):
                    continue
                for field in ("facts", "score"):
                    s = paired_summary(per_snippet(g, field, ids) - per_snippet(ref, field, ids))
                    summary[label][f"{g} - {ref} [{field}]"] = s
                    if field == "facts":
                        print(f"    {g:18s} − {ref:9s} : {fmt(s, 2)}")

    print("\n=== Textes qui parlent du commentaire ===")
    for r in rows:
        if r["mentions_comment"]:
            print(f"  {r['id']} {r['condition']:18s} {r['snippet']:15s} {r['note']}")
    r363 = next(r for r in rows if r["id"] == "T363")
    print(f"\n  T363 (classe « Auf/hooks.DataGridViewENTITY ») : condition {r363['condition']}, "
          f"commentaire : {comment.get(r363['condition'])!r}")

    (d / f"summary_{args.judge}.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=1, ensure_ascii=False),
                                                  encoding="utf-8")


if __name__ == "__main__":
    main()
