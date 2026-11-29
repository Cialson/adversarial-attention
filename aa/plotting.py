"""Style commun des figures (palette catégorielle et rampe séquentielle bleue)."""
import matplotlib as mpl
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap

SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]  # ordre fixe : bleu, orange, aqua, jaune
INK, INK2, MUTED = "#0b0b0b", "#52514e", "#898781"
SURFACE, GRID, AXIS = "#fcfcfb", "#e1e0d9", "#c3c2b7"
# Rampe séquentielle à une seule teinte (bleu clair -> foncé) pour les heatmaps
SEQ = LinearSegmentedColormap.from_list(
    "seq_blue", ["#f0efec", "#86b6ef", "#3987e5", "#256abf", "#184f95", "#0d366b"])


# Rampe divergente : bleu (négatif) <-> gris neutre (0) <-> rouge (positif)
DIV = LinearSegmentedColormap.from_list(
    "div_blue_red", ["#0d366b", "#3987e5", "#f0efec", "#e34948", "#8f1f1f"])


def setup():
    mpl.rcParams.update({
        "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
        "axes.edgecolor": AXIS, "axes.labelcolor": INK2, "axes.titlecolor": INK,
        "axes.titlesize": 11, "axes.labelsize": 9, "axes.titleweight": "bold",
        "xtick.color": MUTED, "ytick.color": MUTED, "xtick.labelsize": 8, "ytick.labelsize": 8,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
        "axes.spines.top": False, "axes.spines.right": False,
        "lines.linewidth": 2, "lines.markersize": 4,
        "legend.frameon": False, "legend.fontsize": 8, "text.color": INK,
        "font.family": "DejaVu Sans", "savefig.dpi": 150, "savefig.bbox": "tight",
    })


def save(fig, path):
    fig.savefig(path)
    plt.close(fig)
