# Agent entraîné sur RCAEval : diagnostic, action et vérification

Le diagnostic hors ligne reposait sur des règles écrites à la main (`diagnose_telemetry`). Cette version ajoute un agent **entraîné** sur le dataset public [RCAEval de Hugging Face](https://huggingface.co/datasets/phamquiluan/RCAEval) (licence MIT, révision `8b6c06a7a15bcecdbf70b611a13b789c5925dc17`). L'agent ne fait pas que diagnostiquer : il **choisit et exécute une action corrective**, puis **vérifie** le rétablissement. La démarche reprend celle des TP5 et TP6 : pipeline DVC, `params.yaml`, suivi MLflow, comparaison de modèles, seuils de promotion, API FastAPI et Docker.

## Données et découpage

| Rôle | Incidents | Systèmes |
| --- | ---: | --- |
| Apprentissage et validation croisée | 210 | Sock Shop (RE2-SS, 90), Train Ticket (RE2-TT, 90), Online Boutique répétition 3 (30) |
| Test tenu à l'écart | 60 | Online Boutique répétitions 1 et 2 (RE2-OB) |

Chaque incident comporte `metrics.parquet` (24 minutes à la seconde : CPU, mémoire, sockets, disque, charge, latences p50 et p90, erreurs par service) et `inject_time.txt`. Les six types de panne sont `cpu`, `mem`, `disk`, `delay`, `loss` et `socket`. Le test contient les 40 incidents déjà utilisés pour évaluer les règles et 20 incidents `loss` et `socket` que les règles ne savent pas nommer. `build_features.py` vérifie qu'aucun incident de test n'entre dans l'apprentissage.

`prepare_training.py` télécharge 540 fichiers (113,7 Mo) depuis la révision épinglée et enregistre leurs empreintes SHA-256 dans `data/training_manifest.json`. Les données et les tables de features restent hors Git ; DVC les reconstruit.

## Formulation du diagnostic

Un incident est découpé en **candidats**, un par service observé (12 pour Online Boutique, environ 68 pour Train Ticket). Pour chaque candidat et chaque famille de métriques, `incident_ml.py` compare une fenêtre de référence de cinq minutes à une fenêtre observée :

- décalage robuste de la médiane et du 90ᵉ centile (en écarts absolus médians) ;
- log-ratio des médianes et des écarts-types ;
- rang du service parmi les services de l'incident et écart avec le meilleur concurrent.

Ces 49 features ne contiennent pas le nom du service : le modèle appris sur Sock Shop et Train Ticket s'applique à Online Boutique. Le classifieur attribue à chaque candidat `none` ou l'un des six types de panne. La cause racine est le candidat dont la probabilité de panne est la plus haute.

**Exemples sains.** Pour chaque incident, une seconde paire de fenêtres est prise avant la panne (référence contre une période normale antérieure), avec tous les services étiquetés `none`. Sans ces exemples, le modèle n'avait jamais vu de période saine et signalait une panne sur 38 % à 40 % des fenêtres normales : impossible, dans ces conditions, de vérifier un rétablissement.

## Expériences (MLflow `incident-it-diagnostic-entraine`)

Validation croisée en 5 plis **groupés par incident** (l'incident et sa fenêtre saine restent dans le même pli) :

| Modèle | Service + type exacts | Service exact | Top 3 | Type exact | Fausses alertes sur fenêtres saines |
| --- | ---: | ---: | ---: | ---: | ---: |
| Régression logistique | 86,7 % | 94,3 % | 98,1 % | 91,4 % | **37,6 %** (écarté) |
| **Forêt aléatoire** | **86,7 %** | **94,8 %** | **99,0 %** | 90,5 % | **5,7 %** |
| Gradient boosting | 82,9 % | 92,4 % | 98,1 % | 88,6 % | 7,6 % |

Règle de sélection (`params.yaml`) : le meilleur taux exact parmi les modèles sous 10 % de fausses alertes. La régression logistique, à égalité sur le diagnostic, est écartée : elle déclencherait une alerte sur plus d'une période saine sur trois. La forêt aléatoire est réentraînée sur les 210 incidents et sauvegardée dans `models/diagnostic.joblib` avec ses métadonnées.

## Diagnostic sur le test tenu à l'écart

| Indicateur (60 incidents RE2-OB) | Agent entraîné | Règles |
| --- | ---: | ---: |
| Service et type exacts | **53/60 (88,3 %)** | 27/60 (45,0 %) |
| Service exact | 58/60 (96,7 %) | — |
| Vrai service dans le top 3 | 60/60 (100 %) | — |
| Sur les 40 incidents cpu/mem/disk/delay | **35/40** | 27/40 |
| Fausses alertes sur 60 fenêtres saines | **0/60** | — |
| Abstentions (score < 0,3) | 1/60 | 0/60 |

Par type : `cpu` 10/10, `mem` 10/10, `socket` 10/10, `delay` 9/10, `loss` 8/10, `disk` 6/10. Détail cas par cas : `metrics/test_predictions.csv`. Le modèle n'est livré que si `evaluate_model.py` valide les seuils de `params.yaml` (≥ 60 % exacts, ≥ 85 % top 3, ≤ 10 % de fausses alertes, au moins autant que les règles sur les 40 incidents comparables).

## L'agent agit : boucle d'action et de vérification

RCAEval est un enregistrement : on ne peut pas réparer le système d'origine. `remediation.py` **rejoue** donc l'incident comme un système vivant (`ReplayEnvironment`) :

```
Alerte → 5 min observées → modèle : service + type de panne
   ↓  score < 0,3 ?                         → ESCALADE (confiance faible)
   ↓  service qui stocke des données ?     → ESCALADE (db, mongo, redis…)
Plan : action du catalogue + historique des résolutions (SQLite)
   ↓  pas d'autorisation ?                  → ESCALADE (validation humaine)
Action exécutée sur le service
   ↓
30 s d'attente puis 3 min de mesures → même modèle
   ↓  score < 0,3 ET au moins divisé par 2 → RÉSOLU, mémorisé
   ↓  sinon                                 → 2ᵉ diagnostic puis ESCALADE
```

| Panne diagnostiquée | Action | Outil d'injection RCAEval neutralisé |
| --- | --- | --- |
| `cpu` | Arrêter le processus qui sature le CPU | `stress-ng` |
| `mem` | Redémarrer le conteneur | `stress-ng` |
| `disk` | Arrêter les écritures disque parasites | `stress-ng` |
| `delay` | Retirer la règle de latence réseau | `tc qdisc` |
| `loss` | Retirer la règle de perte de paquets | `tc qdisc` |
| `socket` | Recycler le pool de connexions | épuisement des sockets |

**Effet de l'action (simulé, et c'est assumé).** L'environnement seul connaît la vraie panne. Si le service et l'action sont les bons, les métriques suivantes sont de **vraies mesures normales** prises plus tôt dans l'enregistrement (distinctes de la fenêtre de référence). Sinon la panne reste active : la phase de panne observée est rejouée en boucle. L'agent ne voit que les métriques ; il vérifie avec son modèle, sans accès à la vérité terrain.

### Résultats de la boucle (`evaluate_agent.py`, 60 incidents de test)

| Mesure | Résultat |
| --- | ---: |
| Incidents résolus et vérifiés de bout en bout | **52/60 (86,7 %)** |
| Escalades après échec de vérification | 7/60 |
| Escalade pour confiance faible (aucune action) | 1/60 |
| Contrôle « bonne action » : rétablissement reconnu | **60/60** |
| Contrôle « mauvaise action » : fausse résolution | **0/60** |
| Incident déclaré résolu avec une mauvaise action | **0** |

Les 7 diagnostics erronés ont tous conduit à une mauvaise action, que la vérification a détectée avant d'escalader. Aucune erreur ne passe donc pour une réussite.

### Deux défauts trouvés en mesurant, puis corrigés

1. **Des pannes qui s'arrêtent seules.** Dans certains enregistrements, l'injection s'arrête avant la fin (score retombé à 0,00 au bout de 4 minutes, `faulty_timesteps` minimal de 210 s). Rejouer la suite brute faisait croire qu'une mauvaise action réparait. Correction : une panne non corrigée reste active dans le rejeu.
2. **Les pannes au signal faible.** Après une mauvaise action, deux incidents (score initial 0,19 et 0,34) restaient juste sous le seuil de 0,3 : 2 fausses résolutions sur 60. Correction : le rétablissement exige aussi que le score soit **au moins divisé par deux**. Résultat : 0 fausse résolution, sans perdre un seul vrai rétablissement (60/60).

### Erreurs typiques du diagnostic

- **Disque lu comme mémoire (4 cas)** : sur Online Boutique, une panne disque fait aussi monter la mémoire (cache de pages). Le service est juste ; l'action « redémarrer » est inefficace, la vérification le voit, l'agent escalade.
- **`loss` attribuée à un appelant ou lue comme `delay` (2 cas)** : la perte de paquets se manifeste surtout par des retransmissions, donc par de la latence, y compris chez les services appelants.
- **`currencyservice` `delay` attribué à `frontend` (1 cas)** : la latence remonte la chaîne d'appels jusqu'au frontal.

## Utilisation dans le laboratoire en direct

Le laboratoire n’utilise plus de règle écrite à la main : son **agent métriques** interroge ce même modèle. Le laboratoire est une mini-boutique dont le serveur HTTP et le temps de réponse sont réels, et dont les métriques des 12 services sont rejouées depuis trois incidents de test (`currencyservice_cpu_1`, `currencyservice_socket_1`, `productcatalogservice_disk_1`). La vérification exige à la fois un temps de réponse revenu sous 250 ms et des métriques jugées normales par le modèle. Le scénario `persistent` montre l’intérêt des deux : les métriques redeviennent normales, mais le serveur reste lent à cause d’une seconde cause cachée.

## Garde-fous

- L'action n'est exécutée **qu'avec l'autorisation explicite** (`allow_remediation`, case à cocher). Sinon le plan est journalisé et l'incident escaladé.
- **Une seule action automatique** par incident, puis escalade si la vérification échoue.
- Seuil de confiance (`guardrail.min_confidence` = 0,3) et services stockant des données (`db`, `mongo`, `mysql`, `redis`, `rabbitmq`) réservés à un humain.
- `POST /api/v1/diagnostic` n'accepte qu'un identifiant RCAEval validé par expression régulière et présent sur le serveur.
- Chaque exécution est journalisée dans SQLite (`diagnoses`), avec toutes les étapes, l'action et la vérité terrain ; les résolutions vérifiées alimentent la mémoire consultée au plan suivant.

## Limites

1. **L'effet de l'action est simulé** par rejeu : la correction parfaite rétablit des mesures normales réelles, mais un vrai système pourrait mettre plus longtemps à revenir ou rechuter. Le tester sur un vrai déploiement Online Boutique est la piste prioritaire.
2. Le test porte sur Online Boutique, système déjà vu à l'apprentissage via la répétition 3. Une évaluation sur un système inconnu (apprendre sur SS+OB, tester sur TT) reste à faire.
3. L'heure d'injection sert d'heure d'alerte ; une détection réelle arriverait avec un retard.
4. Les journaux et les traces ne sont pas utilisés ; ils aideraient à distinguer `disk` de `mem` et à localiser `loss`.
5. 35 incidents par type de panne à l'apprentissage : les taux par type sur 10 incidents de test ont une incertitude d'environ ±30 points.

## Rejouer

```powershell
python -m pip install -r requirements-mlops.txt
python -m dvc repro
python -m dvc metrics show
python -m mlflow ui --backend-store-uri ./var/mlruns --host 127.0.0.1 --port 5000
```

Sans DVC : `python prepare_training.py`, `python build_features.py`, `python train.py`, `python evaluate_model.py`, `python evaluate_agent.py`.
