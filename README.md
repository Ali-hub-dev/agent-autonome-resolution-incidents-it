# Agent autonome de résolution d’incidents IT

[![Tests et conteneur](https://github.com/Ali-hub-dev/agent-autonome-resolution-incidents-it/actions/workflows/ci.yml/badge.svg)](https://github.com/Ali-hub-dev/agent-autonome-resolution-incidents-it/actions/workflows/ci.yml)

Un agent qui **détecte** une lenteur sur une boutique en ligne de 12 services, **trouve** le service et le type de panne responsables grâce à un modèle entraîné sur de vraies pannes, **répare** quand l’opérateur l’y autorise, puis **vérifie** le rétablissement. En cas de doute, d’alerte de sécurité ou d’échec, il passe la main à un humain.

**Démarrage rapide** (Python 3.11) :

```powershell
python -m pip install -r requirements.txt
python -m uvicorn incident_api:app --host 127.0.0.1 --port 8000
```

ou `docker compose up --build --wait`. Puis ouvre la [mini-boutique](http://127.0.0.1:8100/) pour déclencher une panne et le [tableau de bord](http://127.0.0.1:8000/) pour suivre l’agent.

Pour comprendre et présenter le projet : [guide de soutenance](GUIDE-SOUTENANCE.md). Pour la méthode et les résultats détaillés : [docs/agent-entraine.md](docs/agent-entraine.md).

## Agent entraîné sur un dataset Hugging Face

L’agent de diagnostic est **entraîné** sur [RCAEval (Hugging Face, licence MIT)](https://huggingface.co/datasets/phamquiluan/RCAEval) : 210 incidents réels de microservices (Sock Shop, Train Ticket, Online Boutique) pour l’apprentissage, 60 incidents Online Boutique tenus à l’écart pour le test. Trois modèles sont comparés dans MLflow ; la forêt aléatoire est retenue. L’agent **agit** : il choisit l’action corrective du type de panne, l’exécute si elle est autorisée sur un rejeu de l’incident, puis vérifie le rétablissement avec son modèle.

| Sur 60 incidents de test | Agent entraîné | Règles écrites à la main |
| --- | ---: | ---: |
| Service et type de panne exacts | **88,3 %** | 45,0 % |
| Fausses alertes sur 60 périodes saines | 0 % | — |
| Incidents résolus et vérifiés (action autorisée) | **52/60** | — |
| Mauvaise action déclarée résolue | **0** | — |

Sur une **application jamais vue** (apprentissage sur les deux autres systèmes seulement, `evaluate_generalisation.py`), le diagnostic exact tombe à 74 % sur Online Boutique, 76 % sur Sock Shop et 52 % sur Train Ticket (68 services, 26 % de fausses alertes) : c’est la principale limite mesurée.

Pipeline (TP5) : `python -m dvc repro` télécharge les données, calcule les features, entraîne, évalue le diagnostic puis la boucle d’action, et applique les seuils de promotion. Le tableau de bord et `POST /api/v1/diagnostic` exposent l’agent. Méthode, résultats, erreurs et limites : [docs/agent-entraine.md](docs/agent-entraine.md).

## Ouvrir le tableau de bord

Avec Python 3.11, exécute ces commandes dans le dossier du projet.

```powershell
python -m pip install -r requirements.txt
python -m uvicorn incident_api:app --host 127.0.0.1 --port 8000
```

Ouvre [le tableau de bord](http://127.0.0.1:8000/). Dans l’onglet **Laboratoire en direct**, choisis **Sauvegarde en cours** et coche l’autorisation d’agir : le modèle entraîné désigne le service et la panne, l’agent agit, puis vérifie le temps de réponse et les métriques. Essaie aussi **Signal de sécurité** et **Saturation disque (piège)** pour voir deux escalades. Les incidents sont consultables dans l’historique après redémarrage. L’API stocke les événements et les résolutions dans `var/incidents.sqlite3`. `INCIDENT_DB` permet de choisir un autre fichier SQLite.

**Démonstration en deux fenêtres.**

1. Ouvre la **mini-boutique** : [http://127.0.0.1:8100/](http://127.0.0.1:8100/). Choisis une panne (processeur saturé, réseau lent, connexions épuisées, paquets perdus, ou le piège « disque saturé ») et clique sur **Déclencher la panne**. La boutique devient lente pour de vrai (environ 550 ms).
2. Reviens sur le **tableau de bord** : la sonde détecte la lenteur en trois secondes et l’agent entraîné fait son diagnostic (service et type de panne). Il **attend ton autorisation**.
3. Clique sur **Autoriser l’agent à réparer** : il applique la réparation, vérifie le temps de réponse et les métriques, puis révèle la vraie panne pour comparer.

`AUTO_REMEDIATION=1` autorise la sonde à réparer seule, sans clic (utilisé par la CI). `LAB_PORT` change le port de la boutique ; s’il est déjà pris, elle démarre sur un port libre, indiqué par le lien du tableau de bord.

L’API est décrite dans [Swagger](http://127.0.0.1:8000/docs). Les simulations ont leur propre service HTTP local et se limitent aux scénarios prédéfinis.

| Route | Utilisation |
| --- | --- |
| `GET /api/v1/health` | Vérifie que l’application répond. |
| `GET /api/v1/monitoring` | Consulte le statut de la sonde continue, la dernière mesure, le dernier incident automatique et l’état de la panne en cours. |
| `POST /api/v1/monitoring/repair` | Autorise l’agent entraîné à réparer la panne en cours sur la mini-boutique, puis renvoie l’incident et la vraie panne. |
| `POST /api/v1/incidents` | Lance une simulation et renvoie son verdict. Le corps `{"scenario":"slow","allow_remediation":true}` autorise la pause dans le laboratoire. |
| `GET /api/v1/incidents` | Liste les incidents enregistrés par date décroissante. |
| `GET /api/v1/incidents/{id}` | Consulte les mesures, les indices et le verdict d’un incident. |
| `GET /api/v1/diagnostic/model` | Fiche du modèle entraîné : version, paramètres, scores de validation et de test. |
| `GET /api/v1/diagnostic/cases` | Incidents RCAEval disponibles sur le serveur. |
| `POST /api/v1/diagnostic` | Lance l’agent entraîné sur un incident RCAEval rejoué (`{"case":"re2ob_checkoutservice_delay_1","allow_remediation":true}`) : diagnostic, plan, action si autorisée, vérification ou escalade. |
| `GET /api/v1/diagnostic/history` | Dernières exécutions de l’agent entraîné, avec leurs étapes. |

### Lancer avec Docker

Docker est demandé pour le jalon de semaine 3. Démarre Docker Desktop puis lance `docker compose up --build --wait`. L’adresse du tableau de bord est la même qu’avec Python. Pour essayer les deux modes simultanément, renseigne `$env:INCIDENT_PORT = "8001"` avant de lancer Compose. Le volume Compose conserve les incidents entre deux lancements du conteneur.

### Voir une correction sans clic

Au démarrage de l’API, la sonde interroge environ chaque seconde la mini-boutique. Trois réponses consécutives au-dessus de **250 ms** ouvrent un incident ; une réponse revenue sous le seuil la réarme. Par défaut, l’agent diagnostique puis attend l’autorisation de l’opérateur. Pour une démonstration entièrement autonome (panne programmée 4 secondes après le démarrage, réparation sans clic) :

```powershell
$env:INCIDENT_DEMO_AFTER = "4"
$env:AUTO_REMEDIATION = "1"
python -m uvicorn incident_api:app --host 127.0.0.1 --port 8000
```

Les mêmes variables fonctionnent avec `docker compose up --build --wait`. Garde un seul processus Uvicorn à la fois pour n’avoir qu’une boutique surveillée.

## 1. Lancer les tests

Ouvre PowerShell dans le dossier du projet. Chaque simulation démarre son propre serveur et le ferme à la fin.

```powershell
python --version
python -m pip install -r requirements-dev.txt
python -m unittest -v
python incident_lab.py --scenario healthy
python incident_lab.py --scenario slow
python incident_lab.py --scenario slow
python incident_lab.py --scenario unknown
python incident_lab.py --scenario security
python incident_lab.py --scenario persistent
python incident_lab.py --scenario disk
$LASTEXITCODE
```

Pour obtenir la couverture locale, exécute `python -m coverage run --source=incident_api,incident_lab,incident_engine,incident_monitor,incident_ml,diagnostic_api,remediation -m unittest discover -v` puis `python -m coverage report -m`. La qualité du code se vérifie avec `python -m ruff check .` (style et bugs probables) et `python -m mypy` (typage). GitHub Actions lance le lint, le typage, les tests, le pipeline DVC complet avec ses seuils de promotion, puis teste dans le conteneur une détection et une réparation automatiques.

| Scénario | Ce que tu dois observer |
| --- | --- |
| `healthy` | Trois réponses sous 250 ms, aucune intervention. Code de sortie `0`. |
| `slow` | Une sauvegarde sature le CPU de `currencyservice`. Le modèle la désigne, l’agent arrête le processus, trois réponses sous 250 ms et des métriques normales confirment. Code `0`. |
| `unknown` | Fuite de connexions au signal faible : le modèle n’est pas assez sûr (score < 0,3), escalade sans action. Code `2`. |
| `security` | Un signal de sécurité bloque l’intervention, même si la cause est trouvée. Code `2`. |
| `persistent` | L’action corrige la sauvegarde (métriques normales) mais une seconde cause cachée maintient la lenteur HTTP. Nouvelle collecte puis escalade. Code `2`. |
| `disk` | Saturation disque de `productcatalogservice` lue comme une fuite mémoire : le redémarrage est sans effet, la vérification le voit, escalade. Code `2`. |

Les mesures varient selon la charge de la machine. Au deuxième passage de `slow`, le plan cite le premier incident résolu. `incidents.sqlite3` conserve les résolutions vérifiées des nouveaux lancements. `incidents.jsonl` conserve les étapes et les indices de chaque lancement, regroupés par `incident_id`. Pour afficher les derniers événements avec leurs détails, utilise PowerShell.

```powershell
Get-Content .\incidents.jsonl -Tail 8 | ForEach-Object { $_ | ConvertFrom-Json | ConvertTo-Json -Depth 6 }
```

## 2. Comprendre l’architecture

```text
Sonde HTTP /service (temps de réponse réel) → alerte après 3 réponses > 250 ms
        ↓
Coordinateur → 4 agents en parallèle
   ├── Agent métriques → modèle entraîné sur RCAEval : classe les 12 services de la mini-boutique
   ├── Agent système   → tâches de fond en cours
   ├── Agent réseau    → sonde témoin /live
   └── Agent sécurité  → signaux, en lecture seule (bloque toute action)
        ↓
Confiance ≥ 0,3 ? service non protégé ? → plan (action du type de panne + historique SQLite)
        ↓  autorisation
Action sur la mini-boutique
        ↓
Vérification : 3 mesures HTTP ≤ 250 ms ET modèle : plus aucun service anormal
        ↓
Résolution enregistrée, ou nouveau diagnostic puis escalade
```

| Composant | Rôle et outil |
| --- | --- |
| `incident_lab.py` | Mini-boutique : serveur HTTP local réel (30 ms ou 550 ms selon la panne) et métriques des 12 services d’Online Boutique rejouées en accéléré depuis un incident RCAEval réel. La panne active n’est connue que du laboratoire. |
| `run_incident` dans `incident_engine.py` | Orchestre les quatre agents avec `ThreadPoolExecutor`, applique les garde-fous, exécute l’action autorisée et vérifie le résultat. |
| `incident_ml.py`, `remediation.py` | Modèle entraîné (features, diagnostic), catalogue d’actions et rejeu des métriques. |
| `IncidentMemory` | Enregistre les interventions vérifiées dans SQLite et retrouve les résolutions de même cause (`service:panne`). |
| `incident_api.py` et `web/` | Exposent le moteur via FastAPI et affichent le tableau de bord. |
| `test_incident_engine.py` | Teste les décisions du coordinateur avec le vrai modèle et des temps de réponse contrôlés. |
| `test_incident_api.py` | Vérifie les routes, le refus des cibles externes, l’escalade, la persistance et la détection automatique. |

**Ce qui est réel et ce qui est rejoué.** Le serveur, le temps de réponse mesuré, la sonde, l’action (qui rend vraiment le serveur rapide) et la décision du modèle sont réels. Les métriques des 12 services viennent d’enregistrements RCAEval réels, rejoués en accéléré : l’agent observe cinq minutes de métriques sans attendre cinq minutes.

## 3. Évaluer le diagnostic sur 20 incidents RCAEval

Le dossier `data/evaluation/rcaeval/` contient les métriques, les journaux et l’heure d’injection de **40 cas officiels RE2-OB**. La sélection couvre cinq services d’Online Boutique et quatre types de panne par service (`cpu`, `mem`, `disk`, `delay`). Les deux premières répétitions de chaque combinaison donnent vingt cas par série. Les traces restent disponibles à la source. [RCAEval sur Hugging Face](https://huggingface.co/datasets/phamquiluan/RCAEval/tree/8b6c06a7a15bcecdbf70b611a13b789c5925dc17)

Installe PyArrow si nécessaire, puis lance l’évaluation et zoome sur un cas.

```powershell
python -m pip install pyarrow
python evaluate_rcaeval.py
python evaluate_rcaeval.py --metrics-only
python evaluate_rcaeval.py --case 2
python evaluate_rcaeval.py --case 3
python evaluate_rcaeval.py --repetition 2 --min-exact 15
python -m unittest -v
```

Le script rejoue l’heure d’injection comme heure d’alerte et compare cinq minutes avant avec cinq minutes après. Le moteur classe les hausses de CPU, mémoire, activité disque et latence p90. Si la première hypothèse concerne la latence, un autre service peut passer devant si sa hausse absolue de latence est au moins deux fois plus forte et si ses journaux montrent au moins autant d’entrées dans chacune des deux fenêtres. Une couverture d’au moins cinq entrées par fenêtre est requise. L’évaluateur compare ensuite le premier diagnostic au service et au type attendus dans `cases.parquet`. Le mode `--metrics-only` reproduit le classement initial sans lire les journaux.

| Indicateur | Métriques seules | Métriques et logs |
| --- | ---: | ---: |
| Service exact | 18/20 | 19/20 |
| Type de panne exact | 15/20 | 15/20 |
| Service et type exacts | 13/20 | 14/20 |
| Service et type exacts sur les pannes réseau | 3/5 | 4/5 |
| Abstentions | 0/20 | 0/20 |

Dans le cas **2**, les métriques seules classent `emailservice` en premier à cause de sa hausse proportionnelle de latence. Les logs de `checkoutservice` contiennent **450 puis 481 entrées**, contre **150 puis 160** pour `emailservice`. Associée à sa hausse absolue de latence plus importante, cette activité fait remonter `checkoutservice`, la cause attendue. C’est le seul cas dont le verdict change. Dans le cas **3**, une hausse du CPU masque encore la panne disque de `checkoutservice`.

La règle a été élaborée en examinant la première répétition. La deuxième répétition de ces vingt couples service et panne est la série de confirmation. Elle donne **14/20** avec les métriques seules et **15/20** avec les logs. Avec les logs, le service est correctement identifié dans **20/20** cas et le type de panne dans **15/20** cas. Les deux séries proviennent de la même application de test. Les fichiers de confirmation totalisent 9 467 322 octets et proviennent de la même révision Hugging Face. La détection et la correction sont mesurées sur le laboratoire HTTP.

## 4. Dossier de remise

- [Guide complet pour comprendre et défendre le projet](GUIDE-SOUTENANCE.md)

- [Dossier de cadrage et livrables de semaine 1](docs/semaine1/README.md)
- [Fiches de suivi L1, L2 et L3](docs/suivi/README.md)
- [Agent entraîné : données, modèles, résultats et limites](docs/agent-entraine.md)
- [Reproduction DVC, expériences MLflow et paquet Python](docs/mlops.md)
- [Déroulé de soutenance et recette](docs/soutenance.md)

L’équipe complète les identités et les contributions, vérifie les attributions des livrables et reporte les preuves de projet dans son dépôt. Le workflow GitHub Actions est fourni dans `.github/workflows/ci.yml`.
#   a g e n t - a u t o n o m e - r e s o l u t i o n - i n c i d e n t s - i t  
 