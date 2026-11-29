"""Étape 1 : vérification de l'environnement.

Ce script ne fait encore aucune expérience. Il vérifie que tout ce dont on
aura besoin aux étapes suivantes fonctionne :
  1. le GPU est visible et le bf16 est supporté ;
  2. le modèle se charge avec attn_implementation="eager" ;
  3. output_attentions=True renvoie bien les matrices A (une par couche),
     et chaque ligne de A est une distribution de probabilité causale ;
  4. le gradient remonte bien de A jusqu'aux embeddings d'entrée
     (indispensable pour PGD et GCG) ;
  5. le serveur Ollama (le futur juge) répond.

Lancement : .venv/Scripts/python.exe scripts/00_check_env.py [--model Qwen/Qwen2.5-0.5B-Instruct]
"""
import argparse
import time

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

SEED = 0


def check_gpu() -> torch.device:
    assert torch.cuda.is_available(), "CUDA indisponible : torch CPU installé ?"
    dev = torch.device("cuda")
    props = torch.cuda.get_device_properties(dev)
    print(f"[GPU] {props.name} | {props.total_memory / 2**30:.1f} Gio | "
          f"cc {props.major}.{props.minor} | bf16={torch.cuda.is_bf16_supported()}")
    # Illustration de la précision : 1 + 2^-8 n'est pas représentable en bf16
    # (7 bits de mantisse), alors qu'il l'est en fp32 (23 bits).
    x = torch.tensor(1 + 2**-8)
    print(f"[dtype] 1+2^-8 -> fp32: {x.float().item():.6f} | bf16: {x.bfloat16().item():.6f}")
    return dev


def load_model(name: str, dev: torch.device, dtype: torch.dtype):
    t0 = time.time()
    tok = AutoTokenizer.from_pretrained(name)
    model = AutoModelForCausalLM.from_pretrained(
        name, dtype=dtype, attn_implementation="eager"
    ).to(dev)
    model.eval()
    for p in model.parameters():  # poids gelés : on n'optimisera que les entrées
        p.requires_grad_(False)
    cfg = model.config
    print(f"[modèle] {name} chargé en {time.time() - t0:.1f}s | {cfg.num_hidden_layers} couches, "
          f"{cfg.num_attention_heads} têtes Q, {cfg.num_key_value_heads} têtes KV, d={cfg.hidden_size} | "
          f"VRAM allouée {torch.cuda.memory_allocated() / 2**30:.2f} Gio")
    return tok, model


def check_attentions_and_grad(tok, model, dev):
    code = "int add(int a, int b) { return a + b; }"
    msgs = [{"role": "user", "content": f"Explique ce que fait cette fonction :\n```c\n{code}\n```"}]
    ids = tok.apply_chat_template(msgs, add_generation_prompt=True, return_tensors="pt",
                                  return_dict=True)["input_ids"].to(dev)
    L = ids.shape[1]

    # On passe par inputs_embeds (et pas input_ids) : c'est là que PGD agira.
    emb = model.get_input_embeddings()(ids).detach().float().requires_grad_(True)
    out = model(inputs_embeds=emb.to(model.dtype), output_attentions=True)
    attns = out.attentions  # tuple de longueur n_couches, chaque A : [batch, têtes, L, L]
    A = attns[0][0].float()
    print(f"[attention] {len(attns)} matrices, forme {tuple(attns[0].shape)} (L={L} tokens)")

    row_sums = A.sum(-1)
    upper = torch.triu(A, diagonal=1).abs().max().item()
    print(f"[attention] sommes des lignes ∈ [{row_sums.min():.4f}, {row_sums.max():.4f}] (attendu 1) | "
          f"max au-dessus de la diagonale = {upper:.2e} (attendu 0 : masque causal)")

    # Gradient d'une quantité dépendant de A par rapport aux embeddings d'entrée.
    # Ici une quantité arbitraire (masse moyenne hors token 0) juste pour vérifier
    # que le graphe de calcul passe bien par les matrices d'attention.
    obj = torch.stack([1 - a[0, :, 1:, 0].float().mean() for a in attns]).mean()
    obj.backward()
    g = emb.grad
    print(f"[gradient] ||∂obj/∂emb|| = {g.norm():.3e} | NaN={torch.isnan(g).any().item()} | "
          f"pic VRAM {torch.cuda.max_memory_allocated() / 2**30:.2f} Gio")
    assert g.norm() > 0 and not torch.isnan(g).any()


def check_ollama():
    try:
        import ollama
        names = [m.model for m in ollama.list().models]
        print(f"[ollama] serveur OK, modèles : {names}")
    except Exception as e:  # le juge n'est utile qu'à l'étape 7
        print(f"[ollama] indisponible ({type(e).__name__}: {e}) — à lancer avant l'étape 7")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct")
    ap.add_argument("--dtype", default="float32", choices=["float32", "bfloat16"])
    args = ap.parse_args()

    torch.manual_seed(SEED)
    dev = check_gpu()
    tok, model = load_model(args.model, dev, getattr(torch, args.dtype))
    check_attentions_and_grad(tok, model, dev)
    check_ollama()
    print("OK : environnement prêt.")
