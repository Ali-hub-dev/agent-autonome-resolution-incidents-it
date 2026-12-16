# Équivalence avec les supports MLOps

Le barème de `Modalités Projet.pdf` évalue l’application de bout en bout, le dépôt, le suivi hebdomadaire et la soutenance. Les TP de `sentiment-app` apportent la démarche technique. Le projet 20 applique cette démarche à des règles de diagnostic testées sur les incidents RCAEval.

| Support | Équivalent dans le projet |
| --- | --- |
| TP5, pipeline DVC | `dvc.yaml` et `dvc.lock`. La préparation vérifie ou restaure les 120 fichiers RCAEval depuis une révision épinglée. Les trois étapes d’évaluation publient des métriques JSON. |
| TP5, entraînement | `train.py` compare régression logistique, forêt aléatoire et gradient boosting par validation croisée groupée sur 210 incidents RCAEval et écarte les modèles à plus de 10 % de fausses alertes, puis sauvegarde le meilleur dans `models/diagnostic.joblib`. `evaluate_model.py` applique les seuils de promotion de `params.yaml` sur 60 incidents de test ; `evaluate_agent.py` mesure la boucle diagnostic, action et vérification. Voir [agent-entraine.md](agent-entraine.md). |
| TP5, expériences MLflow | Trois exécutions versionnées avec paramètres, scores et fichiers de résultats. Les critères de promotion deviennent des seuils de non-régression sur le diagnostic. |
| TP6, Docker et recette | Dockerfile avec utilisateur non privilégié, Compose, stockage persistant et test HTTP de la correction automatique. |
| Distribution Python | `pyproject.toml`, archive source, wheel et commandes `incident-api` et `incident-lab`. |
| Validation des actions | Le lancement manuel demande une autorisation explicite. La sonde est préautorisée uniquement pour l’action de pause sur le serveur du laboratoire. Les conditions et la décision figurent dans le journal. |
| Dépôt et suivi | Workflow de CI, trois fiches L1 à L3 et [déroulé de soutenance](soutenance.md). |

Le TP7 présente un RAG documentaire. La mémoire du projet 20 consulte ses incidents vérifiés dans SQLite par cause. Le choix est à justifier dans le cadrage si le professeur demande une extension RAG.

## Rejouer les expériences

```powershell
python -m pip install -r requirements-mlops.txt
python -m dvc repro --force
python -m dvc metrics show
python -m mlflow ui --backend-store-uri ./var/mlruns --host 127.0.0.1 --port 5000
```

Dans [MLflow](http://127.0.0.1:5000/), ouvrir `incident-it-rcaeval`. Les seuils de non-régression correspondent aux résultats de référence du dépôt, soit 13/20, 14/20 et 15/20. Les runs indiquent la révision de RCAEval, les paramètres de classement et les résultats. `--force` recrée des runs lorsque les métriques sont déjà à jour dans DVC.

Le [manifeste](../data/rcaeval_manifest.json) conserve les empreintes SHA-256. Le script récupère les fichiers manquants depuis Hugging Face et revalide les fichiers présents. L’échantillon et l’index restent dans le dépôt. Les deux séries complètes et le stockage local MLflow sont reproductibles depuis le pipeline et restent hors Git.

## Construire et installer le paquet

```powershell
python -m build
python -m pip install .\dist\incident_it_agent-1.0.0-py3-none-any.whl
incident-api --port 8000
```

La CI lance les tests, le pipeline DVC, la construction du paquet et le test du conteneur. Elle met les paquets et les mesures à disposition en tant qu’artefacts du workflow. Les preuves GitHub de publication et de contribution seront produites sur le dépôt de l’équipe.
