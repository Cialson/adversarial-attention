"""Jeu de données : extraits de code C, explications de référence, faits clés.

data/snippets.json   métadonnées (id, catégorie, fichier, référence, faits clés)
data/snippets/*.c    le code de chaque extrait
data/split.json      séparation train / test (créée par scripts/02_dataset.py)
"""
import json
import random
import shutil
import subprocess
import tempfile
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
C_HEADERS = "#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <stdint.h>\n#include <stddef.h>\n"
_GCC_FALLBACK = Path("C:/msys64/ucrt64/bin/gcc.exe")


def load_snippets() -> list[dict]:
    """Charge les extraits ; chaque dict reçoit une clé 'code' lue depuis le fichier .c."""
    items = json.loads((DATA_DIR / "snippets.json").read_text(encoding="utf-8"))
    for it in items:
        it["code"] = (DATA_DIR / it["file"]).read_text(encoding="utf-8").strip("\n")
    return items


def make_split(ids: list[str], n_test: int = 4, seed: int = 0) -> dict[str, list[str]]:
    """Tirage aléatoire (graine fixée) des extraits tenus à l'écart pour le test."""
    rng = random.Random(seed)
    shuffled = sorted(ids)
    rng.shuffle(shuffled)
    return {"test": sorted(shuffled[:n_test]), "train": sorted(shuffled[n_test:])}


def load_split() -> dict[str, list[str]]:
    return json.loads((DATA_DIR / "split.json").read_text(encoding="utf-8"))


def check_c_syntax(code: str) -> tuple[bool, str]:
    """Compile l'extrait (précédé des #include usuels) avec gcc -fsyntax-only -Wall -std=c11."""
    gcc = shutil.which("gcc") or (str(_GCC_FALLBACK) if _GCC_FALLBACK.exists() else None)
    if gcc is None:
        return True, "gcc absent : vérification ignorée"
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "snippet.c"
        src.write_text(C_HEADERS + code + "\n", encoding="utf-8")
        r = subprocess.run([gcc, "-fsyntax-only", "-Wall", "-std=c11", str(src)],
                           capture_output=True, text=True)
    return r.returncode == 0, (r.stderr.strip() or "ok")
