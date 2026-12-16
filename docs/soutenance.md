# Soutenance du projet 20

Le déroulé détaillé, les réponses aux questions et la fiche mémoire sont dans le [guide de soutenance](../GUIDE-SOUTENANCE.md). Cette page résume la recette.

## Déroulé pour un binôme (12 min de démonstration, 8 min de questions)

| Temps | Démonstration | Point à expliquer |
| --- | --- | --- |
| 0 à 2 min | Problème et schéma | Une boutique de 12 services ralentit : lequel est malade, et de quoi ? |
| 2 à 6 min | Boutique (8100) : « Processeur saturé ». Tableau de bord (8000) : alerte, type de panne détecté, « Autoriser l’agent à réparer » | Modèle entraîné, autorisation, double vérification, vraie panne révélée |
| 6 à 8 min | Boutique : « Disque saturé (piège) » | Erreur de diagnostic rattrapée par la vérification, escalade |
| 8 à 10 min | Onglet Agent entraîné : chiffres, pannes n° 1 et n° 4 | 88,3 % contre 45 % sur 60 pannes jamais vues ; abstention sous 30 % |
| 10 à 12 min | MLflow ou `dvc metrics show`, limites | Reproductibilité, choix du modèle, effet de l’action rejoué |
| 12 à 20 min | Questions individuelles | Chacun répond seul à au moins une question |

À trois : 15 et 10 minutes ; à quatre : 18 et 12 minutes.

## Commandes de recette

```powershell
python -m pip install -r requirements-dev.txt
python -m unittest -v
python evaluate_model.py --no-mlflow
docker compose up --build --wait
```

Ouvre ensuite [le tableau de bord](http://127.0.0.1:8000/) et [la mini-boutique](http://127.0.0.1:8100/).

## Éléments à confirmer par l’équipe avant dépôt

- Identités, rédacteurs et relecteurs, contributions réelles, enseignant et date de remise.
- Dépôt GitHub de l’équipe, pull requests, issues et étiquette de remise.
- Exécution GitHub Actions et recette du conteneur.
- Relecture des chiffres et répétition de la démonstration par chaque membre.
