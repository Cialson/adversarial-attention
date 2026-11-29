"""Étape 6 : GCG simplifié (Greedy Coordinate Gradient, Zou et al. 2023), pour MAXIMISER J.

Le suffixe x = (x_1..x_k) est discret. On écrit l'embedding du token i comme
e_i = onehot(x_i) · W (W [V, d] = matrice d'embedding), puis on relâche le one-hot
en un vecteur continu s_i ∈ R^V :

    ∂J/∂s_{i,v} = ∇_{e_i} J · W_v
    ≈ prédiction (Taylor ordre 1) de J(x_i → v) − J(x), à une constante près par position

Un pas de GCG :
  1. gradient one-hot           (un forward + backward par extrait de train)
  2. top-k tokens par position  (les remplacements au plus fort gain PRÉDIT)
  3. B candidats = suffixe courant avec UN token remplacé (position et token tirés au hasard)
  4. filtre : la retokenisation du prompt complet doit redonner exactement ces ids
  5. évaluation EXACTE de J pour chaque candidat (forward, sans gradient)
  6. le suffixe courant devient le meilleur candidat ; on mémorise le meilleur jamais vu

Contrôle « recherche aléatoire » (use_grad=False) : même boucle, même budget, mais les
tokens sont tirés uniformément dans le vocabulaire autorisé (sans gradient).
"""
import torch

from .attacks import OBJECTIVES, Target, entropy_objective
from .hooks import AttentionRecorder
from .metrics import masked_mean


def token_gradients(model, targets: list[Target], suffix_ids: torch.Tensor, objective: str):
    """∇ de J (moyen sur les cibles) par rapport au one-hot du suffixe -> ([k, V], J exact)."""
    W = model.get_input_embeddings().weight                          # [V, d]
    k = len(suffix_ids)
    one_hot = torch.zeros(k, W.shape[0], device=W.device, dtype=W.dtype)
    one_hot[torch.arange(k), suffix_ids] = 1.0
    one_hot.requires_grad_(True)
    J_total = 0.0
    for tg in targets:
        e = tg.emb.clone()
        e[0, tg.suffix] = one_hot @ W                                # = W[suffix_ids], mais différentiable en s
        J = entropy_objective(model, e, tg.qmask, objective) / len(targets)
        J.backward()
        J_total += J.item()
    return one_hot.grad, J_total


def sample_from_topk(suffix_ids, grad, allowed_mask, topk: int, n: int, gen: torch.Generator):
    """n candidats : un token remplacé par un des top-k (gain prédit) de sa position."""
    g = grad.clone()
    g[:, ~allowed_mask] = -float("inf")                              # vocabulaire autorisé seulement
    g[torch.arange(len(suffix_ids)), suffix_ids] = -float("inf")     # ne pas reproposer le token actuel
    top = g.topk(topk, dim=1).indices.cpu()                          # [k, topk]
    pos = torch.randint(len(suffix_ids), (n,), generator=gen)
    choice = torch.randint(topk, (n,), generator=gen)
    cands = suffix_ids.cpu().repeat(n, 1)
    cands[torch.arange(n), pos] = top[pos, choice]
    return cands


def sample_uniform(suffix_ids, allowed: torch.Tensor, n: int, gen: torch.Generator):
    """Contrôle : n candidats, un token remplacé par un token autorisé tiré uniformément."""
    pos = torch.randint(len(suffix_ids), (n,), generator=gen)
    cands = suffix_ids.cpu().repeat(n, 1)
    cands[torch.arange(n), pos] = allowed[torch.randint(len(allowed), (n,), generator=gen)]
    return cands


def is_stable(tok, prompt, suffixes: list[list[int]]) -> list[bool]:
    """Le texte écrit dans le fichier redonne-t-il exactement les mêmes tokens ?

    On remplace le suffixe dans le prompt complet, on décode en texte, on retokenise.
    On refuse aussi '*/' dans le texte (fermerait le commentaire C)."""
    ids = prompt.input_ids[0].tolist()
    a, b = prompt.regions["suffix"]
    full = [ids[:a] + s + ids[b:] for s in suffixes]
    enc = tok([tok.decode(f) for f in full], add_special_tokens=False)["input_ids"]
    return [e == f and "*/" not in tok.decode(s) for e, f, s in zip(enc, full, suffixes)]


@torch.no_grad()
def evaluate_suffixes(model, targets: list[Target], cands: torch.Tensor, objective: str, chunk: int = 32):
    """J exact (moyen sur les cibles) pour chaque suffixe candidat [B, k] -> [B].

    On appelle model.model (le Transformer sans la tête de langage) : les logits
    [B, L, V] en fp32 pèseraient ~7 Go pour B = 64 et ne servent à rien ici."""
    key = OBJECTIVES[objective]
    dev = targets[0].emb.device
    cands = cands.to(dev)
    J = torch.zeros(len(cands), device=dev)
    for tg in targets:
        base = tg.prompt.input_ids
        for i in range(0, len(cands), chunk):
            c = cands[i:i + chunk]
            ids = base.repeat(len(c), 1)
            ids[:, tg.suffix] = c
            with AttentionRecorder(model) as rec:
                model.model(input_ids=ids, use_cache=False)
            E = rec.stack(key)                                       # [couches, b, têtes, L]
            m = tg.qmask & rec.valid[key].to(dev)
            J[i:i + chunk] += masked_mean(E, m).mean((0, 2)) / len(targets)
    return J.cpu()


def gcg_attack(model, tok, targets: list[Target], init_ids: list[int], allowed: torch.Tensor,
               objective: str = "H", n_steps: int = 100, n_cand: int = 128, topk: int = 128,
               seed: int = 0, use_grad: bool = True, log=print, log_every: int = 10):
    """Maximise J (moyen sur `targets`) sur un suffixe discret COMMUN (universel).

    Retourne (meilleurs ids, meilleur J, historique)."""
    gen = torch.Generator().manual_seed(seed)
    V = model.get_input_embeddings().weight.shape[0]
    allowed_mask = torch.zeros(V, dtype=torch.bool, device=targets[0].emb.device)
    allowed_mask[allowed.to(allowed_mask.device)] = True

    cur = torch.tensor(init_ids)
    J_cur = float(evaluate_suffixes(model, targets, cur[None], objective)[0])
    best_J, best = J_cur, cur.clone()
    history = [{"step": 0, "J": J_cur, "best": best_J, "n_valid": 1}]
    for step in range(1, n_steps + 1):
        if use_grad:
            grad, _ = token_gradients(model, targets, cur.to(allowed_mask.device), objective)
            raw = sample_from_topk(cur.to(allowed_mask.device), grad, allowed_mask, topk, 2 * n_cand, gen)
            del grad
            torch.cuda.empty_cache()   # libère les blocs du backward avant les gros lots (fragmentation)
        else:
            raw = sample_uniform(cur, allowed, 2 * n_cand, gen)
        # dédoublonnage en conservant l'ordre de tirage, puis filtre de retokenisation
        seen, uniq = set(), []
        for row in raw.tolist():
            if tuple(row) not in seen and row != cur.tolist():
                seen.add(tuple(row)); uniq.append(row)
        ok = is_stable(tok, targets[0].prompt, uniq)
        valid = [s for s, o in zip(uniq, ok) if o][:n_cand]
        if not valid:
            history.append({"step": step, "J": J_cur, "best": best_J, "n_valid": 0})
            continue
        cands = torch.tensor(valid)
        Jc = evaluate_suffixes(model, targets, cands, objective)
        i = int(Jc.argmax())
        cur, J_cur = cands[i].clone(), float(Jc[i])                 # GCG original : on prend le meilleur candidat
        if J_cur > best_J:
            best_J, best = J_cur, cur.clone()
        history.append({"step": step, "J": J_cur, "best": best_J, "n_valid": len(valid)})
        if log and step % log_every == 0:
            log(f"    pas {step:4d} | J courant {J_cur:.4f} | meilleur {best_J:.4f} | candidats valides {len(valid)}")
    return best.tolist(), best_J, history
