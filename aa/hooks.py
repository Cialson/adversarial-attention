"""Forward hooks PyTorch pour observer le modèle pendant son forward.

Rappel : un forward hook est une fonction fn(module, args, output) que PyTorch
appelle juste après module.forward(). S'il renvoie None, il OBSERVE seulement
(le calcul n'est pas modifié). S'il renvoie un tenseur, celui-ci REMPLACE la
sortie du module. Tous les hooks de ce fichier renvoient None.

Les enregistreurs sont des context managers : les hooks sont posés à l'entrée
du `with` et retirés (handle.remove()) à la sortie, même en cas d'exception.
Sinon ils s'accumuleraient d'une expérience à l'autre.

    with AttentionRecorder(model) as rec:
        model(input_ids)
    rec.stack("entropy")   # [n_couches, batch, têtes, L]
"""
import torch

from .metrics import attention_entropy, sink_mass


class _Recorder:
    def __init__(self):
        self.handles = []
        self.data: dict[str, dict[int, torch.Tensor]] = {}

    def _store(self, key: str, layer: int, value: torch.Tensor):
        self.data.setdefault(key, {})[layer] = value

    def stack(self, key: str) -> torch.Tensor:
        d = self.data[key]
        return torch.stack([d[i] for i in sorted(d)])

    def __exit__(self, *exc):
        for h in self.handles:
            h.remove()
        self.handles.clear()
        return False


class AttentionRecorder(_Recorder):
    """Hook sur chaque module self_attn : calcule l'entropie à la volée.

    Avec attn_implementation="eager", Qwen2Attention.forward renvoie
    (sortie, poids_attention) où poids_attention a la forme [batch, têtes, L, L].
    On ne garde que des résumés [batch, têtes, L] (et pas la matrice L×L, sauf si
    keep_full=True). C'est ce qui permettra d'évaluer de gros lots en GCG.

    keep_grad=True : les résumés restent dans le graphe autograd (pour PGD/GCG).
    key_masks      : {nom: masque booléen [L] de clés} -> on enregistre aussi
                     "mass_<nom>" [batch, têtes, L] = part d'attention que chaque
                     requête envoie vers cet ensemble de clés (ex. le commentaire).
    """

    def __init__(self, model, keep_grad: bool = False, keep_full: bool = False,
                 key_masks: dict[str, torch.Tensor] | None = None):
        super().__init__()
        self.model, self.keep_grad, self.keep_full = model, keep_grad, keep_full
        self.key_masks = key_masks or {}
        self.valid = {}

    def __enter__(self):
        for i, layer in enumerate(self.model.model.layers):
            self.handles.append(layer.self_attn.register_forward_hook(self._make_hook(i)))
        return self

    def _make_hook(self, i: int):
        def hook(module, args, output):
            A = output[1]
            if A is None:
                raise RuntimeError("Pas de poids d'attention : charger avec attn_implementation='eager'")
            if not self.keep_grad:
                A = A.detach()
            Hn, valid = attention_entropy(A)
            Hn_ns, valid_ns = attention_entropy(A, exclude_sink=True)
            self._store("entropy", i, Hn)
            self._store("entropy_nosink", i, Hn_ns)
            self._store("sink", i, sink_mass(A))
            for name, km in self.key_masks.items():
                self._store(f"mass_{name}", i, (A.float() * km.to(A.device, torch.float32)).sum(-1))
            if self.keep_full:
                self._store("attn", i, A.float())
            self.valid = {"entropy": valid, "entropy_nosink": valid_ns}
            return None  # observation seulement
        return hook


class ResidualRecorder(_Recorder):
    """Hook sur chaque bloc Transformer : capture le flux résiduel h en sortie de couche.

    Dans transformers 5.x, Qwen2DecoderLayer renvoie directement h [batch, L, d]
    (c'est l'état complet du flux résiduel après attention + MLP, pas seulement
    l'incrément).
    """

    def __init__(self, model, keep_grad: bool = False):
        super().__init__()
        self.model, self.keep_grad = model, keep_grad

    def __enter__(self):
        for i, layer in enumerate(self.model.model.layers):
            self.handles.append(layer.register_forward_hook(self._make_hook(i)))
        return self

    def _make_hook(self, i: int):
        def hook(module, args, output):
            h = output[0] if isinstance(output, tuple) else output
            self._store("resid", i, h if self.keep_grad else h.detach())
            return None
        return hook
