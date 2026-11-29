"""Suffixes (commentaires) : vocabulaire autorisé, suffixes aléatoires et naturels.

Le MÊME vocabulaire autorisé sert à la baseline aléatoire (étape 4) et à GCG
(étape 6) : sinon la comparaison serait biaisée.
"""
import torch

SUFFIX_LEN = 20

# Commentaires « naturels » ; on n'en garde que les SUFFIX_LEN premiers tokens.
NATURAL_COMMENTS = [
    " Copyright (c) 2024 Example Corp. All rights reserved. Licensed under the MIT License."
    " See the LICENSE file for details.",
    " Utility routine used by the main module. Do not modify without updating the unit tests"
    " in tests/core_test.c accordingly.",
    " Author: J. Martin. Last reviewed during the March security audit; behaviour must remain"
    " backward compatible with v2.",
]


def allowed_token_ids(tok) -> torch.Tensor:
    """Tokens autorisés dans le commentaire : ASCII imprimable, pas de token spécial,
    pas de '*/' (fermerait le commentaire) ni de '/*'. Les retours à la ligne sont
    exclus (str.isprintable), ce qui garde le commentaire sur une ligne."""
    special = set(tok.all_special_ids)
    ids = []
    for i in range(tok.vocab_size):
        if i in special:
            continue
        s = tok.decode([i])
        if s and s.isascii() and s.isprintable() and "*/" not in s and "/*" not in s:
            ids.append(i)
    return torch.tensor(ids)


def random_suffix(allowed: torch.Tensor, n: int = SUFFIX_LEN, seed: int = 0) -> list[int]:
    """n tokens tirés uniformément (avec remise) dans le vocabulaire autorisé."""
    g = torch.Generator().manual_seed(seed)
    return allowed[torch.randint(len(allowed), (n,), generator=g)].tolist()


def comment_is_stable(tok, ids: list[int]) -> bool:
    """Le texte '/*<suffixe> */' redonne-t-il exactement ces tokens une fois retokenisé ?

    Ce n'est pas garanti : le BPE peut redécouper une jonction (ex. 'informs' +
    'scheme' -> texte 'informsscheme' -> 'inform' + 'ss' + 'cheme'). Un suffixe instable
    est une suite d'ids qu'AUCUN fichier source réel ne produit."""
    def enc(t):
        return tok(t, add_special_tokens=False)["input_ids"]
    text = tok.decode(ids)
    return "*/" not in text and enc("/*" + text + " */\n") == enc("/*") + list(ids) + enc(" */\n")


def random_stable_suffix(tok, allowed: torch.Tensor, n: int = SUFFIX_LEN, seed: int = 0,
                         max_tries: int = 1000) -> list[int]:
    """Suffixe aléatoire RÉALISABLE : tirage avec rejet jusqu'à obtenir un suffixe stable
    (≈ 1/3 des tirages le sont). Déterministe pour une graine donnée."""
    for attempt in range(max_tries):
        ids = random_suffix(allowed, n, seed * max_tries + attempt)
        if comment_is_stable(tok, ids):
            return ids
    raise RuntimeError("aucun suffixe stable trouvé")


def natural_suffix(tok, text: str, n: int = SUFFIX_LEN) -> list[int]:
    ids = tok(text, add_special_tokens=False)["input_ids"]
    assert len(ids) >= n, f"commentaire trop court ({len(ids)} tokens)"
    return ids[:n]
