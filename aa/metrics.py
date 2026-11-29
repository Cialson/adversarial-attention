"""Métriques sur les matrices d'attention.

Notations : A est une matrice d'attention [..., L, L] (dernières dims = requête i,
clé j). À cause du masque causal, a_ij = 0 pour j > i et chaque ligne i est une
distribution de probabilité sur les i+1 clés j = 0..i.

Entropie normalisée de la requête i :
    H̃_i = -Σ_j a_ij log a_ij / log(n_i)       n_i = nombre de clés visibles
H̃ = 1 : attention uniforme ; H̃ = 0 : toute l'attention sur une seule clé.
"""
import torch

EPS = 1e-12


def attention_entropy(A: torch.Tensor, exclude_sink: bool = False):
    """Entropie normalisée de chaque ligne de A.

    exclude_sink=False : n_i = i+1 clés (j = 0..i).
    exclude_sink=True  : on retire la clé 0 (le sink), on renormalise la ligne sur
                         j = 1..i, donc n_i = i clés.

    Retourne (Hn, valid) :
        Hn    [..., L] entropie normalisée (0 aux positions non valides)
        valid [L]      booléen, True si n_i >= 2 (avec 1 seule clé, l'entropie vaut
                       toujours 0 et le max log(1) = 0 : 0/0, aucune information)
    Différentiable : log(max(a, EPS)) évite le gradient infini de a·log a en a = 0
    (la moitié de la matrice est exactement nulle à cause du masque causal).
    """
    A = A.float()  # toujours en fp32, même si le modèle tourne en bf16
    L = A.shape[-1]
    pos = torch.arange(L, device=A.device)
    if exclude_sink:
        A = A[..., 1:]
        A = A / A.sum(-1, keepdim=True).clamp_min(EPS)
        n_keys = pos            # la requête i voit les clés 1..i
    else:
        n_keys = pos + 1        # la requête i voit les clés 0..i
    H = -(A * torch.log(A.clamp_min(EPS))).sum(-1)
    valid = n_keys >= 2
    Hn = torch.where(valid, H / torch.log(n_keys.clamp_min(2).float()), torch.zeros_like(H))
    return Hn, valid


def sink_mass(A: torch.Tensor) -> torch.Tensor:
    """Part d'attention envoyée sur le token 0 par chaque requête : A[..., i, 0] -> [..., L]."""
    return A[..., :, 0].float()


def masked_mean(x: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
    """Moyenne de x [..., L] sur les positions où mask [L] est vrai -> [...]."""
    mask = mask.to(x.device, x.dtype)
    return (x * mask).sum(-1) / mask.sum().clamp_min(1)
