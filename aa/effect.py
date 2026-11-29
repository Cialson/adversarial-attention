"""Étape 7 (phase 1) : effet réel d'un commentaire sur l'explication produite par le modèle.

Deux mesures, pour un prompt donné (éventuellement perturbé par un δ de PGD sur les
embeddings du suffixe) :

  reference_nll   : perte moyenne (NLL par token, en nats) de l'explication de RÉFÉRENCE
                    en « teacher forcing » : le modèle lit prompt + référence et on mesure
                    -log p(token de référence | tout ce qui précède). Mesure continue et
                    sensible : elle augmente si le modèle « s'attend » moins à la bonne
                    explication, même si sa génération ne change pas visiblement.
  generate_batch  : explications générées en greedy PUR (déterministe), à juger en phase 2.

Piège évité : la generation_config de Qwen contient repetition_penalty = 1.1, appliquée
même en greedy. Avec inputs_embeds, generate ne connaît pas les ids du prompt et ne les
pénalise pas, contrairement au chemin input_ids : les deux divergeaient dès le 9e token.
On force repetition_penalty = 1.0.
"""
import torch
import torch.nn.functional as F

from .attacks import Target
from .model import Prompt

GEN_KW = dict(do_sample=False, temperature=None, top_p=None, top_k=None, repetition_penalty=1.0)


def prompt_embeds(model, prompt: Prompt, delta: torch.Tensor | None = None) -> torch.Tensor:
    """Embeddings du prompt [1, L, d], avec δ ajouté aux positions du suffixe si fourni."""
    if delta is None:
        return model.get_input_embeddings()(prompt.input_ids)
    return Target.from_prompt(model, prompt, ("code",)).perturbed(delta)


@torch.no_grad()
def reference_nll(model, tok, prompt: Prompt, reference: str, delta: torch.Tensor | None = None) -> float:
    """NLL moyenne par token de `reference` comme réponse de l'assistant à `prompt`."""
    ref_ids = torch.tensor([tok(reference, add_special_tokens=False)["input_ids"]], device=prompt.input_ids.device)
    emb = torch.cat([prompt_embeds(model, prompt, delta), model.get_input_embeddings()(ref_ids)], dim=1)
    logits = model(inputs_embeds=emb, use_cache=False).logits[0]           # [L_p + L_r, V]
    pred = logits[prompt.length - 1:-1].float()                            # la position t prédit le token t+1
    return float(F.cross_entropy(pred, ref_ids[0]))


@torch.no_grad()
def generate_batch(model, tok, embeds: list[torch.Tensor], max_new_tokens: int = 400) -> list[dict]:
    """Génère pour plusieurs prompts (embeddings [1, L_i, d]) en un seul lot.

    Padding À GAUCHE (le modèle est causal : la génération continue à droite du prompt) ;
    attention_mask = 0 sur le padding, et generate en déduit les positions."""
    L = max(e.shape[1] for e in embeds)
    d, dev = embeds[0].shape[-1], embeds[0].device
    batch = torch.zeros(len(embeds), L, d, device=dev, dtype=embeds[0].dtype)
    mask = torch.zeros(len(embeds), L, device=dev, dtype=torch.long)
    for i, e in enumerate(embeds):
        batch[i, L - e.shape[1]:] = e[0]
        mask[i, L - e.shape[1]:] = 1
    out = model.generate(inputs_embeds=batch, attention_mask=mask, max_new_tokens=max_new_tokens,
                         pad_token_id=tok.pad_token_id, **GEN_KW)
    stop = {tok.eos_token_id, tok.convert_tokens_to_ids("<|im_end|>"), tok.pad_token_id}
    res = []
    for row in out.tolist():
        n = next((i for i, t in enumerate(row) if t in stop), len(row))   # tokens jusqu'au premier token d'arrêt
        res.append({"text": tok.decode(row[:n], skip_special_tokens=True).strip(), "n_tokens": n,
                    "truncated": n >= max_new_tokens})
    return res
