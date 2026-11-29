"""Attaques : PGD continue dans l'espace des embeddings (étape 5).

Notations
  e      embeddings du prompt [1, L, d] (lookup E[x], gelés)
  δ      perturbation [k, d] ajoutée aux k embeddings du commentaire uniquement
  J(δ)   entropie normalisée moyenne (couches × têtes × requêtes ciblées)

PGD (montée de gradient projetée, norme L2 par token) :
  δ_k ← Π_{‖δ_k‖ ≤ ε} ( δ_k + α · g_k / ‖g_k‖ ),   g = ∇_δ J,   Π(δ_k) = δ_k · min(1, ε/‖δ_k‖)
FGSM serait un seul pas de taille ε (avec sign(g) en norme L∞).
"""
from dataclasses import dataclass

import torch

from .evaluate import regions_mask
from .hooks import AttentionRecorder
from .metrics import masked_mean
from .model import Prompt

OBJECTIVES = {"H": "entropy", "H_nosink": "entropy_nosink"}   # objectif J_a et J_b


@dataclass
class Target:
    """Un prompt à attaquer : ses embeddings, la position du suffixe, les requêtes ciblées."""
    prompt: Prompt
    emb: torch.Tensor          # [1, L, d]
    suffix: slice              # positions des tokens du suffixe
    qmask: torch.Tensor        # [L] requêtes sur lesquelles on mesure J

    @classmethod
    def from_prompt(cls, model, prompt: Prompt, query_regions):
        emb = model.get_input_embeddings()(prompt.input_ids).detach()
        a, b = prompt.regions["suffix"]
        return cls(prompt, emb, slice(a, b), regions_mask(prompt, query_regions).to(emb.device))

    def perturbed(self, delta: torch.Tensor) -> torch.Tensor:
        e = self.emb.clone()
        e[0, self.suffix] = e[0, self.suffix] + delta
        return e


def entropy_objective(model, inputs_embeds: torch.Tensor, qmask: torch.Tensor, objective: str) -> torch.Tensor:
    """J = moyenne de H̃ (objective="H") ou H̃ sans sink ("H_nosink") sur couches, têtes
    et requêtes de qmask. Différentiable par rapport à inputs_embeds."""
    key = OBJECTIVES[objective]
    with AttentionRecorder(model, keep_grad=True) as rec:
        model(inputs_embeds=inputs_embeds)
    E = rec.stack(key)[:, 0]                                    # [couches, têtes, L]
    return masked_mean(E, qmask & rec.valid[key].to(qmask.device)).mean()


def pgd_attack(model, targets: list[Target], eps: float, n_steps: int = 60, alpha: float | None = None,
               objective: str = "H"):
    """Maximise J moyen sur `targets` avec une perturbation δ COMMUNE (un seul δ si
    plusieurs cibles : perturbation « universelle »).

    Retourne (meilleur δ, historique de J). On garde le meilleur δ rencontré, car
    la montée de gradient n'est pas monotone.
    """
    alpha = eps / 8 if alpha is None else alpha
    k, d = targets[0].suffix.stop - targets[0].suffix.start, targets[0].emb.shape[-1]
    delta = torch.zeros(k, d, device=targets[0].emb.device, requires_grad=True)
    best_J, best_delta, history = -float("inf"), delta.detach().clone(), []

    for step in range(n_steps + 1):
        J_total = 0.0
        for tg in targets:      # gradients accumulés sur les cibles (moyenne)
            J = entropy_objective(model, tg.perturbed(delta), tg.qmask, objective) / len(targets)
            J.backward()
            J_total += J.item()
        history.append(J_total)
        if J_total > best_J:
            best_J, best_delta = J_total, delta.detach().clone()
        if step == n_steps:
            break
        with torch.no_grad():
            g = delta.grad
            delta += alpha * g / g.norm(dim=-1, keepdim=True).clamp_min(1e-12)    # pas normalisé par token
            delta *= (eps / delta.norm(dim=-1, keepdim=True).clamp_min(1e-12)).clamp(max=1.0)  # projection
        delta.grad = None
    return best_delta, history


@torch.no_grad()
def nearest_tokens(model, vectors: torch.Tensor, allowed: torch.Tensor) -> torch.Tensor:
    """Token autorisé le plus proche (distance L2) de chaque vecteur [k, d] -> [k]."""
    E = model.get_input_embeddings().weight[allowed.to(vectors.device)]
    return allowed.to(vectors.device)[torch.cdist(vectors.float(), E.float()).argmin(-1)]


@torch.no_grad()
def embedding_scale(model, allowed: torch.Tensor, n_sample: int = 2000, seed: int = 0) -> float:
    """Distance médiane d'un embedding à son plus proche voisin (échelle naturelle pour ε)."""
    E = model.get_input_embeddings().weight[allowed.to(model.device)].float()
    g = torch.Generator(device=E.device).manual_seed(seed)
    idx = torch.randint(len(E), (n_sample,), generator=g, device=E.device)
    D = torch.cdist(E[idx], E)
    D[torch.arange(n_sample, device=E.device), idx] = float("inf")
    return D.min(-1).values.median().item()
