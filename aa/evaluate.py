"""Évaluation de l'état attentionnel d'un prompt, restreinte à un ensemble de requêtes.

Les métriques sont moyennées sur les requêtes choisies (typiquement celles qui
suivent le commentaire adversarial, les seules qu'il peut influencer à cause du
masque causal), et renvoyées par couche (moyenne sur les têtes) ou par couche × tête.
"""
import numpy as np
import torch

from .hooks import AttentionRecorder
from .metrics import masked_mean
from .model import Prompt

COMMENT_REGIONS = ("com_open", "suffix", "com_close")


def regions_mask(prompt: Prompt, names) -> torch.Tensor:
    m = torch.zeros(prompt.length, dtype=torch.bool)
    for n in names:
        if n in prompt.regions:
            m |= prompt.region_mask(n)
    return m


@torch.no_grad()
def attention_stats(model, prompt: Prompt, query_regions, inputs_embeds: torch.Tensor | None = None,
                    per_head: bool = False) -> dict[str, np.ndarray]:
    """Métriques moyennées sur les requêtes de query_regions :
       H, H_nosink, sink, comment_mass (part d'attention envoyée vers le commentaire).

    inputs_embeds : si fourni, on fait le forward sur ces embeddings (perturbés par
                    PGD) au lieu de prompt.input_ids.
    per_head      : False -> [couches] (moyenne sur les têtes) ; True -> [couches, têtes].
    """
    dev = prompt.input_ids.device
    comment = regions_mask(prompt, COMMENT_REGIONS).to(dev)
    with AttentionRecorder(model, key_masks={"comment": comment}) as rec:
        if inputs_embeds is None:
            model(prompt.input_ids)
        else:
            model(inputs_embeds=inputs_embeds)
    q = regions_mask(prompt, query_regions).to(dev)
    pos = torch.arange(prompt.length, device=dev)
    E, E_ns = rec.stack("entropy")[:, 0], rec.stack("entropy_nosink")[:, 0]
    out = {
        "H": masked_mean(E, q & rec.valid["entropy"].to(dev)),
        "H_nosink": masked_mean(E_ns, q & rec.valid["entropy_nosink"].to(dev)),
        "sink": masked_mean(rec.stack("sink")[:, 0], q & (pos >= 1)),
        "comment_mass": masked_mean(rec.stack("mass_comment")[:, 0], q),
    }
    return {k: (v if per_head else v.mean(-1)).cpu().numpy() for k, v in out.items()}
