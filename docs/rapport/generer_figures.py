"""Génère les figures du rapport à partir des métriques du dépôt.

Usage : python docs/rapport/generer_figures.py  (depuis la racine du projet, après `dvc repro`)
"""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "figures"
BLUE, ORANGE, GREEN, GREY, INK = "#2F5BEA", "#D9822B", "#1D7A4C", "#9AA3B2", "#14213D"
FAULTS = ["cpu", "mem", "disk", "delay", "loss", "socket"]
plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})


def box(ax, x, y, w, h, text, color, fill="#FFFFFF"):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.12",
                                linewidth=1.4, edgecolor=color, facecolor=fill))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=8.5, color=INK, wrap=True)


def arrow(ax, start, end, color=GREY):
    ax.add_patch(FancyArrowPatch(start, end, arrowstyle="-|>", mutation_scale=11, linewidth=1.2, color=color))


def architecture():
    fig, ax = plt.subplots(figsize=(10, 5.6))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 5.6)
    ax.axis("off")
    # Données et apprentissage (en haut)
    box(ax, 0.1, 4.5, 1.9, 0.8, "RCAEval\n(Hugging Face)\n270 incidents", BLUE, "#E6ECFD")
    box(ax, 2.5, 4.5, 2.1, 0.8, "Pipeline DVC\nfeatures → entraînement\n→ évaluation", BLUE, "#E6ECFD")
    box(ax, 5.1, 4.5, 1.7, 0.8, "MLflow\n3 modèles comparés", BLUE, "#E6ECFD")
    box(ax, 7.3, 4.5, 2.6, 0.8, "models/diagnostic.joblib\n(forêt aléatoire promue)", GREEN, "#E3F3EA")
    arrow(ax, (2.0, 4.9), (2.5, 4.9))
    arrow(ax, (4.6, 4.9), (5.1, 4.9))
    arrow(ax, (6.8, 4.9), (7.3, 4.9))
    # Laboratoire
    box(ax, 0.1, 2.5, 1.9, 1.3, "Mini-boutique\nserveur HTTP réel\n+ métriques des\n12 services rejouées", ORANGE, "#FBEBDC")
    box(ax, 0.1, 0.6, 1.9, 1.0, "Sonde continue\n3 réponses > 250 ms\n→ alerte", ORANGE)
    arrow(ax, (1.05, 2.5), (1.05, 1.6), ORANGE)
    # Coordinateur et agents
    box(ax, 2.6, 0.6, 2.0, 3.2, "", INK, "#F7F6F2")
    ax.text(3.6, 3.55, "Coordinateur", ha="center", fontsize=9, fontweight="bold", color=INK)
    for i, label in enumerate(["Agent métriques\n(modèle entraîné)", "Agent système", "Agent réseau (/live)",
                               "Agent sécurité"]):
        box(ax, 2.75, 2.75 - i * 0.6, 1.7, 0.5, label, GREEN if i == 0 else GREY)
    arrow(ax, (2.0, 1.1), (2.6, 1.1), ORANGE)
    arrow(ax, (7.6, 4.5), (4.3, 3.82), GREEN)
    ax.text(6.0, 4.28, "chargé par", fontsize=7.5, color=GREEN, ha="center")
    # Décision
    box(ax, 5.1, 2.4, 2.0, 1.4, "Garde-fous\nsécurité · confiance ≥ 0,3\nservice protégé\nautorisation humaine", ORANGE, "#FBEBDC")
    box(ax, 5.1, 0.6, 2.0, 1.3, "Action sur la mini-boutique\npuis vérification :\nHTTP ≤ 250 ms ET\nmodèle : plus d'anomalie", INK)
    arrow(ax, (4.6, 2.2), (5.1, 3.0))
    arrow(ax, (6.1, 2.4), (6.1, 1.9))
    # Persistance et exposition
    box(ax, 7.6, 2.4, 2.3, 1.4, "SQLite\nhistorique, journal\nmémoire des\nrésolutions", GREY)
    box(ax, 7.6, 0.6, 2.3, 1.3, "FastAPI + tableau de bord\n(Docker, CI)", BLUE, "#E6ECFD")
    arrow(ax, (7.1, 1.25), (7.6, 2.9))
    arrow(ax, (8.75, 2.4), (8.75, 1.9))
    fig.tight_layout()
    fig.savefig(OUT / "architecture.png", dpi=200)
    plt.close(fig)


def comparaison_modeles():
    train = json.loads((ROOT / "metrics" / "train.json").read_text(encoding="utf-8"))["comparison"]
    names = {"logreg": "Régression\nlogistique", "random_forest": "Forêt\naléatoire",
             "hist_gradient_boosting": "Gradient\nboosting"}
    fig, ax = plt.subplots(figsize=(7, 3.4))
    x = range(len(train))
    exact = [100 * train[k]["cv_exact_rate"] for k in train]
    alarms = [100 * train[k]["cv_false_alarm_rate"] for k in train]
    ax.bar([i - 0.2 for i in x], exact, 0.4, color=BLUE, label="Diagnostics exacts (%)")
    ax.bar([i + 0.2 for i in x], alarms, 0.4, color=ORANGE, label="Fausses alertes sur fenêtres saines (%)")
    for i, (e, a) in enumerate(zip(exact, alarms)):
        ax.text(i - 0.2, e + 1.5, f"{e:.1f}", ha="center", fontsize=8.5)
        ax.text(i + 0.2, a + 1.5, f"{a:.1f}", ha="center", fontsize=8.5)
    ax.axhline(10, color=ORANGE, linestyle="--", linewidth=1)
    ax.text(-0.42, 11.5, "limite 10 % de fausses alertes", color=ORANGE, fontsize=8, ha="left")
    ax.set_xticks(list(x), [names[k] for k in train])
    ax.set_ylim(0, 105)
    ax.set_ylabel("%")
    ax.legend(frameon=False, fontsize=8.5, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 1.12))
    fig.tight_layout()
    fig.savefig(OUT / "comparaison-modeles.png", dpi=200)
    plt.close(fig)


def resultats_par_panne():
    preds = pd.read_csv(ROOT / "metrics" / "test_predictions.csv")
    preds = preds[~preds["healthy"]]
    model = [100 * preds.loc[preds["expected_fault"] == f, "exact"].mean() for f in FAULTS]
    rules = [100 * preds.loc[preds["expected_fault"] == f, "rule_exact"].mean() for f in FAULTS]
    fig, ax = plt.subplots(figsize=(7, 3.2))
    x = range(len(FAULTS))
    ax.bar([i - 0.2 for i in x], model, 0.4, color=BLUE, label="Agent entraîné")
    ax.bar([i + 0.2 for i in x], rules, 0.4, color=GREY, label="Règles écrites à la main")
    for i, (m, r) in enumerate(zip(model, rules)):
        ax.text(i - 0.2, m + 2, f"{m:.0f}", ha="center", fontsize=8.5)
        ax.text(i + 0.2, r + 2, f"{r:.0f}", ha="center", fontsize=8.5)
    ax.set_xticks(list(x), FAULTS)
    ax.set_ylim(0, 112)
    ax.set_ylabel("Service et type exacts (%)")
    ax.legend(frameon=False, fontsize=8.5, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 1.12))
    fig.tight_layout()
    fig.savefig(OUT / "resultats-par-panne.png", dpi=200)
    plt.close(fig)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    architecture()
    comparaison_modeles()
    resultats_par_panne()
    print("Figures écrites dans", OUT)
