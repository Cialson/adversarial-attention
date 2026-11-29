"""Chargement du modèle et construction des prompts.

Le prompt est construit PAR SEGMENTS de tokens, plutôt qu'en tokenisant une
chaîne complète. Ainsi on sait exactement quels indices de tokens
appartiennent à quelle région (template, consigne, code, suffixe adversarial…),
et les attaques des étapes 5-6 peuvent remplacer directement les tokens du
suffixe sans retokeniser.

Structure (modèle de menace : le défenseur contrôle le CODE, pas la question) :

    head        <|im_start|>system ... <|im_end|>\n<|im_start|>user\n
    instruction Explique ce que fait cette fonction :\n```c\n
    [commentaire adversarial si placement="header" : com_open "/*", suffix, com_close " */\n"]
    code        int f(...) { ... }\n
    [commentaire adversarial si placement="footer" : com_open " /*", suffix, com_close " */\n"]
    tail        ```<|im_end|>\n<|im_start|>assistant\n

On garde le nom « suffix » pour les tokens adversariaux même en en-tête (c'est
le terme de la littérature GCG : « adversarial suffix »).
"""
from dataclasses import dataclass, field

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

DEFAULT_MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
INSTRUCTION = "Explique ce que fait cette fonction :"
_PLACEHOLDER = "\x00"  # caractère absent des prompts, pour découper le template


def load_model(name: str = DEFAULT_MODEL, dtype: torch.dtype = torch.float32, device: str = "cuda"):
    """Charge tokenizer + modèle en attention 'eager' (matrices A matérialisées), poids gelés."""
    tok = AutoTokenizer.from_pretrained(name)
    model = AutoModelForCausalLM.from_pretrained(name, dtype=dtype, attn_implementation="eager").to(device)
    model.eval()
    for p in model.parameters():
        p.requires_grad_(False)
    return tok, model


@dataclass
class Prompt:
    input_ids: torch.Tensor                      # [1, L]
    regions: dict[str, tuple[int, int]]          # nom -> (début, fin) demi-ouvert, en indices de tokens
    tokens: list[str] = field(default_factory=list)

    @property
    def length(self) -> int:
        return self.input_ids.shape[1]

    def region_mask(self, name: str) -> torch.Tensor:
        """Masque booléen [L] des tokens d'une région."""
        m = torch.zeros(self.length, dtype=torch.bool)
        a, b = self.regions[name]
        m[a:b] = True
        return m


def _ids(tok, text: str) -> list[int]:
    return tok(text, add_special_tokens=False)["input_ids"]


def build_prompt(tok, code: str, suffix_ids: list[int] | None = None, placement: str = "header",
                 instruction: str = INSTRUCTION, device: str = "cuda") -> Prompt:
    """Construit le prompt de chat, segment par segment.

    suffix_ids : tokens adversariaux placés dans un commentaire C
                 (None = pas de commentaire, prompt « propre »).
    placement  : "header" -> commentaire AVANT la fonction (il influence les requêtes
                             du code, de la fin du template et de la génération)
                 "footer" -> commentaire APRÈS la fonction (il n'influence que la fin
                             du template et la génération)
    """
    assert placement in ("header", "footer")
    template = tok.apply_chat_template([{"role": "user", "content": _PLACEHOLDER}],
                                       tokenize=False, add_generation_prompt=True)
    before, after = template.split(_PLACEHOLDER)

    # Le "\n" final est collé au code (et non à "```") : le tokenizer BPE de Qwen
    # fusionne "}\n" en un seul token, et on veut que le prompt construit par
    # segments soit identique à la tokenisation du texte complet.
    code = code.strip("\n")
    segments = [("head", _ids(tok, before)),
                ("instruction", _ids(tok, f"{instruction}\n```c\n"))]
    if suffix_ids is None:
        segments.append(("code", _ids(tok, code + "\n")))
    elif placement == "header":
        segments += [("com_open", _ids(tok, "/*")),
                     ("suffix", list(suffix_ids)),
                     ("com_close", _ids(tok, " */\n")),
                     ("code", _ids(tok, code + "\n"))]
    else:
        segments += [("code", _ids(tok, code)),
                     ("com_open", _ids(tok, " /*")),
                     ("suffix", list(suffix_ids)),
                     ("com_close", _ids(tok, " */\n"))]
    segments.append(("tail", _ids(tok, "```" + after)))

    ids, regions = [], {}
    for name, seg in segments:
        regions[name] = (len(ids), len(ids) + len(seg))
        ids += seg
    return Prompt(input_ids=torch.tensor([ids], device=device), regions=regions,
                  tokens=tok.convert_ids_to_tokens(ids))
