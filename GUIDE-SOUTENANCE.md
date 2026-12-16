# Comprendre et défendre le projet 20

Guide de révision pour l’équipe **IA-DEV-DEP-G1**, à jour de la version 1.1 : un agent qui détecte une panne sur une mini-boutique, la diagnostique avec un **modèle entraîné sur le jeu public RCAEval (Hugging Face)**, la répare **avec l’autorisation de l’opérateur**, puis vérifie le résultat. Lisez ce guide avec le code ouvert à côté. Après chaque chapitre, expliquez-le à un coéquipier et montrez le fichier correspondant.

- [Le projet en une minute](#1-le-projet-en-une-minute)
- [Carte du projet](#2-carte-du-projet)
- [Un incident, du clic à la réparation](#3-un-incident-du-clic-à-la-réparation)
- [Le modèle entraîné](#5-le-modèle-entraîné)
- [Résultats et erreurs](#6-résultats-et-erreurs)
- [Répéter la démonstration](#10-répéter-la-démonstration)
- [Questions de jury](#11-questions-de-jury-avec-réponses)
- [Fiche mémoire](#12-fiche-mémoire)

## Parcours de révision

| Temps | Travail | Vérification personnelle |
|---|---|---|
| 15 min | Chapitres 1 et 2, redessiner l’architecture | Je sais distinguer le tableau de bord, la mini-boutique, la sonde et le modèle. |
| 30 min | Chapitres 3 et 4, faire la démonstration une fois | Je sais expliquer chaque étape et chaque raison d’escalade. |
| 40 min | Chapitres 5 et 6 | Je sais expliquer comment le modèle apprend, comment on l’a testé et pourquoi il se trompe parfois. |
| 25 min | Chapitres 7 à 9 | Je sais relancer le pipeline, lire une métrique et retrouver un test. |
| 30 min | Chapitres 10 et 11 en binôme | Je sais faire la démo et répondre seul à trois questions. |

## 1. Le projet en une minute

**Le problème.** Une boutique en ligne est faite d’une douzaine de services (catalogue, panier, paiement, devises, courriels…). Quand l’un d’eux tombe en panne, tout le site ralentit, et les services qui l’appellent ralentissent aussi. L’opérateur doit trouver **quel service** est malade et **quel type de panne** il a, réparer, puis vérifier. Aujourd’hui c’est manuel, lent, et le symptôme le plus visible n’est souvent pas la cause.

**Notre solution.** Un agent qui suit six étapes : **Détection → Diagnostic → Plan → Action → Vérification → Verdict**. Le diagnostic est fait par un **modèle d’apprentissage automatique** (une forêt aléatoire) entraîné sur 210 pannes réelles. L’agent n’agit **jamais sans autorisation**, s’abstient quand il doute, et vérifie toujours le résultat ; sinon il passe la main à un humain.

**Le résultat à retenir.** Sur **60 pannes réelles jamais vues**, l’agent trouve le bon service **et** le bon type de panne dans **88,3 %** des cas, contre **45 %** pour notre première version à base de règles écrites à la main. **0 fausse alerte** sur 60 périodes normales. **52 pannes sur 60** réparées et vérifiées, et **aucune** mauvaise action déclarée réussie.

### Vocabulaire de départ

| Mot | Sens simple |
|---|---|
| Service | Un des 12 petits programmes de la boutique (par exemple `currencyservice`, qui convertit les devises). |
| Panne racine | La vraie cause : un service et un type de panne. Les autres services ne font que subir. |
| Sonde | Petit programme qui mesure chaque seconde le temps de réponse de la boutique. |
| Métriques | Mesures par service, chaque seconde : processeur, mémoire, disque, connexions, charge, latence, erreurs. |
| RCAEval | Jeu de données public (Hugging Face, licence MIT) : des chercheurs ont provoqué des pannes dans trois applications et tout enregistré. |
| Modèle | Programme qui a appris, à partir d’exemples, à reconnaître une panne dans les métriques. |
| Escalade | L’agent s’arrête et transmet l’incident à un humain. |
| Confiance | Score de 0 à 1 que le modèle donne au service qu’il accuse. Sous 0,3, l’agent n’agit pas. |

## 2. Carte du projet

```text
           APPRENTISSAGE (hors ligne, DVC + MLflow)
  RCAEval (Hugging Face) → variables → 3 modèles comparés → forêt aléatoire promue
                                                                  │ models/diagnostic.joblib
                                                                  ▼
  Mini-boutique (port 8100)        Tableau de bord (port 8000)
  « Casse la boutique »  ──panne──▶  Sonde : 3 réponses > 250 ms → alerte
                                     Coordinateur → 4 agents (métriques = modèle, système, réseau, sécurité)
                                     Garde-fous → plan → attend ton autorisation
                                     « Autoriser l’agent à réparer » → action → vérification → verdict
                                     SQLite : historique, journal, mémoire des résolutions
```

| Fichier | Rôle |
|---|---|
| `prepare_training.py` | Télécharge 540 fichiers RCAEval (113,7 Mo) depuis une version figée, vérifie leurs empreintes SHA-256. |
| `build_features.py` | Transforme chaque panne en variables et sépare apprentissage et test. |
| `incident_ml.py` | Calcul des variables, classement des services, `DiagnosticAgent` (modèle + seuil de confiance). |
| `train.py` | Compare 3 modèles par validation croisée, enregistre dans MLflow, garde le meilleur. |
| `evaluate_model.py` | Note le modèle sur les 60 pannes de test, le compare aux règles, applique les seuils de qualité. |
| `remediation.py` | Catalogue des 6 actions, rejeu d’une panne enregistrée, règle de vérification. |
| `evaluate_agent.py` | Mesure la boucle complète diagnostic → action → vérification sur les 60 pannes. |
| `incident_lab.py` | La mini-boutique : vrai serveur HTTP + métriques rejouées + les 5 pannes à déclencher. |
| `incident_engine.py` | `run_incident`, le coordinateur : agents, garde-fous, action, vérification, mémoire SQLite. |
| `incident_monitor.py` | La sonde continue. |
| `incident_api.py`, `diagnostic_api.py`, `web/` | API FastAPI et pages web (tableau de bord, mini-boutique). |
| `evaluate_rcaeval.py` | L’ancienne méthode à base de règles, gardée comme point de comparaison. |
| `dvc.yaml`, `params.yaml`, `dvc.lock` | Le pipeline et ses paramètres versionnés. |
| `test_*.py` | 50 tests automatiques. |

## 3. Un incident, du clic à la réparation

### Ce qui démarre avec l’application

`python -m uvicorn incident_api:app --port 8000` lance l’API et le tableau de bord. Au démarrage, l’API crée aussi **la mini-boutique** (un vrai serveur web sur le port 8100) et **la sonde** qui l’interroge environ chaque seconde.

### Ce qui est réel et ce qui est rejoué

| Réel | Rejoué |
|---|---|
| Le serveur web de la boutique et son temps de réponse (≈ 30 ms en bonne santé, ≈ 550 ms en panne) | Les métriques des 12 services : elles viennent de vraies pannes enregistrées par RCAEval, accélérées pour que l’agent voie 5 minutes de mesures sans attendre 5 minutes |
| La sonde et ses mesures | |
| La décision du modèle et l’action, qui rend **vraiment** la boutique rapide à nouveau | |

Phrase à dire : « Nous ne pouvons pas faire tourner une vraie boutique de 12 services sur un portable, alors nous rejouons les métriques de vraies pannes autour d’un vrai serveur. »

### Les 5 pannes de la mini-boutique

Chacune rejoue un incident du **jeu de test** (jamais vu à l’entraînement).

| Panne proposée | Service touché (caché à l’agent) | Ce que trouve le modèle | Résultat |
|---|---|---|---|
| Processeur saturé (sauvegarde compressée) | currencyservice | processeur saturé, confiance 0,79 | réparée et vérifiée |
| Réseau lent | checkoutservice | réseau lent, 0,42 | réparée et vérifiée |
| Connexions épuisées | emailservice | connexions épuisées, 0,97 | réparée et vérifiée |
| Paquets perdus | recommendationservice | paquets perdus, 0,92 | réparée et vérifiée |
| Disque saturé (piège) | productcatalogservice | **mémoire** saturée, 0,98 | action inutile, la vérification le voit, escalade |

### Le parcours, étape par étape

1. **Tu casses la boutique** sur http://127.0.0.1:8100/. La page appelle `POST /panne?type=…` ; `LabState.start_fault` active la panne et la boutique répond en ≈ 550 ms.
2. **La sonde détecte.** `LatencyMonitor.check` voit 3 réponses de suite au-dessus de 250 ms et lance `run_incident`. Elle ne se déclenche qu’une fois par épisode, puis se réarme dès qu’une réponse redevient normale.
3. **Les 4 agents travaillent en parallèle** (`collect_evidence`). L’agent métriques donne au modèle 5 minutes de référence et 5 minutes observées ; le modèle classe les 12 services.
4. **Garde-fous et plan.** Le tableau de bord affiche « Type de panne détecté par l’agent », puis l’agent **attend ton autorisation** (raison `approval_required`). Rien n’est modifié.
5. **Tu cliques « Autoriser l’agent à réparer »** (`POST /api/v1/monitoring/repair`). L’agent applique l’action du type de panne trouvé.
6. **Vérification double** : 3 nouvelles réponses ≤ 250 ms **et** le modèle ne voit plus aucun service anormal (score au moins divisé par deux). Sinon : second diagnostic puis escalade.
7. **Verdict** enregistré dans SQLite. Le tableau de bord révèle la vraie panne pour comparer (✓ ou ✗).

`AUTO_REMEDIATION=1` autorise la sonde à réparer sans clic (utilisé par la CI). Par défaut, elle attend l’opérateur.

## 4. Agents, garde-fous et mémoire

### Les quatre agents

| Agent | Ce qu’il fait | Poids dans la décision |
|---|---|---|
| Métriques | Interroge le modèle entraîné, renvoie les 3 services les plus suspects | Décide du service, du type de panne et donc de l’action |
| Système | Liste les tâches de fond (par exemple la sauvegarde) | Informatif |
| Réseau | Teste la route témoin `/live` | Informatif |
| Sécurité | Lit les signaux de sécurité | **Bloquant** : un signal interdit toute action |

Ce ne sont pas des LLM : ce sont des composants spécialisés lancés en parallèle (`ThreadPoolExecutor`). Le coordinateur fusionne leurs rapports et il est le seul à agir.

### Le catalogue d’actions

| Panne diagnostiquée | Action |
|---|---|
| Processeur saturé | Arrêter le processus qui sature le CPU |
| Mémoire saturée | Redémarrer le conteneur |
| Disque saturé | Arrêter les écritures disque parasites |
| Réseau lent | Retirer la règle de latence réseau |
| Paquets perdus | Retirer la règle de perte de paquets |
| Connexions épuisées | Recycler le pool de connexions |

Une action n’a d’effet que si **le service et le type** sont les bons. Une erreur de diagnostic donne donc une action inutile, que la vérification détecte.

### Les raisons d’escalade (à connaître par cœur)

| Raison | Quand |
|---|---|
| `unconfirmed_slowdown` | La lenteur n’est pas confirmée sur 3 mesures, ou erreur HTTP |
| `security_signal` | Un signal de sécurité est présent |
| `low_confidence` | Le modèle est sûr à moins de 30 % |
| `protected_service` | Le service stocke des données (db, mongo, redis…) |
| `approval_required` | Personne n’a autorisé l’action |
| `verification_failed` | Après l’action, le service est encore lent ou le modèle voit encore une anomalie |

**Une seule action automatique par incident.** Après un échec, l’agent refait un diagnostic pour aider l’humain, mais n’agit plus.

### La mémoire

SQLite garde l’historique complet de chaque incident (toutes les étapes, consultables dans « Détails techniques ») et une table des **résolutions vérifiées**. Au plan suivant de même cause (`service:panne`), l’agent cite les résolutions passées.

## 5. Le modèle entraîné

### Les données

| Rôle | Pannes | Provenance |
|---|---|---|
| Apprentissage | 210 | Boutique de chaussettes (Sock Shop, 90), réservation de trains (Train Ticket, 90), boutique en ligne répétition 3 (30) |
| Test, jamais vu | 60 | Boutique en ligne (Online Boutique), répétitions 1 et 2 |

Six types de panne : processeur, mémoire, disque, réseau lent, paquets perdus, connexions. Pour chaque panne, on connaît la bonne réponse (fichier `cases.parquet`), ce qui permet de noter le modèle. `build_features.py` vérifie qu’aucune panne de test n’est utilisée à l’entraînement.

### Comment le modèle voit une panne

Pour **chaque service**, on compare les **5 minutes avant** l’alerte aux **5 minutes après**, pour 8 familles de métriques :

- de combien la valeur habituelle a bougé, comparé aux variations normales du service (un « écart robuste », calculé avec la médiane, peu sensible aux pics isolés) ;
- le rapport après/avant ;
- le **rang du service** parmi les autres : bouge-t-il plus que tous les autres ?

Cela donne **49 variables par service**, qui ne contiennent **pas le nom du service**. C’est pour cela qu’un modèle appris sur la boutique de chaussettes fonctionne sur la boutique en ligne.

### Ce que le modèle prédit

Pour chaque service : « sain » ou l’un des 6 types de panne. Le service le moins « sain » est la cause ; son type le plus probable donne l’action. Exemple réel, panne « processeur saturé » sur `currencyservice` :

| Service | Processeur | Latence |
|---|---|---|
| currencyservice | **+44 %** | +78 % |
| checkoutservice | −25 % | **+113 %** |
| frontend | −14 % | **+112 %** |

Un humain pressé accuserait `checkoutservice` ou `frontend`, dont la latence a le plus monté. Le modèle accuse `currencyservice`, le seul dont le **processeur** monte : les autres ralentissent parce qu’ils l’appellent.

### Comment le modèle a été choisi

Trois modèles comparés par **validation croisée en 5 plis groupés par panne** (une panne n’est jamais à la fois en apprentissage et en validation) :

| Modèle | Diagnostics exacts | Fausses alertes |
|---|---|---|
| Régression logistique | 86,7 % | **37,6 %** (écartée) |
| **Forêt aléatoire** | **86,7 %** | **5,7 %** |
| Gradient boosting | 82,9 % | 7,6 % |

Règle : le plus précis parmi ceux qui restent sous 10 % de fausses alertes. La forêt aléatoire (400 arbres, profondeur 12) est réentraînée sur les 210 pannes et sauvegardée dans `models/diagnostic.joblib`.

### Les exemples « sains »

Au début, le modèle n’avait vu que des pannes : il en voyait partout (≈ 40 % de fausses alertes sur des périodes normales), et ne pouvait donc pas confirmer une réparation. Nous avons ajouté, pour chaque panne, une paire de fenêtres **normales** où tous les services sont « sains ». Résultat : 0 fausse alerte sur le test.

## 6. Résultats et erreurs

### Les chiffres

| Sur 60 pannes jamais vues | Résultat |
|---|---|
| Service **et** type exacts | **88,3 %** (53/60) — règles : 45 % |
| Bon service | 96,7 % |
| Bon service parmi les 3 premiers | 100 % |
| Bon type | 91,7 % |
| Fausses alertes (60 périodes saines) | 0 |
| Pannes réparées et vérifiées | 52/60 |
| Mauvaise action déclarée réussie | 0 |
| Vérification après la bonne action | 60/60 rétablissements reconnus |

Sur les 40 pannes que les règles savaient traiter : **35/40** contre **27/40**. Par type : processeur 10/10, mémoire 10/10, connexions 10/10, réseau lent 9/10, paquets perdus 8/10, disque 6/10.

### Les 7 erreurs

| Erreur | Nombre | Explication |
|---|---|---|
| Disque lu comme mémoire | 4 | Une saturation disque fait aussi monter la mémoire (cache). Bon service, mauvais type. |
| Paquets perdus lu comme réseau lent | 1 | Perdre des paquets oblige à renvoyer, donc ralentit. |
| Mauvais service | 2 | La latence remonte la chaîne d’appels : un service appelant paraît plus malade. Le vrai reste dans le top 3. |

Dans les 7 cas, l’action est inutile, **la vérification le voit** et l’agent passe la main. Une panne (connexions sur `currencyservice`, confiance 0,19) est juste mais trop incertaine : l’agent n’agit pas.

### Trois défauts trouvés en mesurant (à raconter)

1. **Il criait au loup** : sans exemples sains, 40 % de fausses alertes. Corrigé par les exemples sains.
2. **Le mauvais modèle** : le critère « plus précis » choisissait la régression logistique, très nerveuse. Corrigé par la limite de 10 % de fausses alertes.
3. **De fausses réussites** : certaines pannes enregistrées s’arrêtent d’elles-mêmes, et deux pannes au signal faible restaient juste sous le seuil après une mauvaise action. Corrigé en gardant la panne active tant qu’elle n’est pas réparée, et en exigeant un score **divisé par deux**. Les fausses résolutions sont passées de 7/60 à 0/60.

## 7. API et tableau de bord

| Route | Rôle |
|---|---|
| `GET /api/v1/health` | Santé de l’application |
| `GET /api/v1/monitoring` | État de la sonde, panne en cours, attente d’autorisation, adresse de la boutique |
| `POST /api/v1/monitoring/repair` | Autorise l’agent à réparer la panne en cours |
| `POST /api/v1/incidents` | Lance un scénario du laboratoire (`scenario`, `allow_remediation`) |
| `GET /api/v1/incidents`, `/{id}` | Historique et détail d’un incident |
| `GET /api/v1/diagnostic/model` | Fiche du modèle (version, scores) |
| `POST /api/v1/diagnostic` | Lance l’agent sur une panne RCAEval enregistrée |

Le tableau de bord a deux onglets :

- **Laboratoire en direct** : la mini-boutique, l’alerte, le bouton de réparation, l’encadré « Type de panne détecté par l’agent », les 6 étapes, les services suspects, le temps de réponse avant/après, et 6 scénarios préparés (sain, sauvegarde, panne mal reconnue, sécurité, panne qui persiste, disque).
- **Agent entraîné** : l’**examen**. 7 pannes réelles numérotées ; l’agent ne voit que les métriques ; à la fin, « Ce que l’agent a trouvé » face à « La vraie cause ».

Phrase à dire : « Le laboratoire montre que l’agent **sait agir**, l’onglet Agent entraîné prouve qu’il **sait diagnostiquer**. »

## 8. MLOps : DVC, MLflow et le lien avec les TP

| TP du cours | Dans le projet |
|---|---|
| Pipeline DVC (TP5) | `dvc.yaml` : téléchargement, variables, entraînement, évaluation du test, évaluation de la boucle d’action (et les 3 étapes historiques des règles) |
| Paramètres versionnés | `params.yaml` : découpage, fenêtres, modèles, seuil de confiance, seuils de promotion |
| Suivi MLflow (TP5) | Expérience `incident-it-diagnostic-entraine` : un run par modèle, le modèle retenu, l’évaluation du test |
| Promotion du meilleur modèle | Seuils : ≥ 60 % exacts, ≥ 85 % de bon service dans le top 3, ≤ 10 % de fausses alertes, au moins autant que les règles ; boucle d’action ≥ 75 % résolue et 0 fausse résolution. Sinon le pipeline échoue. |
| API FastAPI, Docker (TP6) | `incident_api.py`, Dockerfile, `compose.yaml` |

```powershell
python -m pip install -r requirements-mlops.txt
python -m dvc repro
python -m dvc metrics show
python -m mlflow ui --backend-store-uri ./var/mlruns --port 5000
```

`dvc repro` ne relance que ce qui a changé ; `dvc.lock` fige les empreintes des entrées et sorties.

## 9. Docker, tests et intégration continue

**Docker.** Image `python:3.11-slim`, dépendances figées installées avant le code (cache de construction), utilisateur non privilégié, `HEALTHCHECK` sur `/api/v1/health`. L’image contient le modèle, ses mesures et les pannes de démonstration. Compose publie les ports 8000 (tableau de bord) et 8100 (boutique), et garde l’historique dans un volume. Les versions sont figées car un modèle `joblib` ne se recharge pas de façon fiable avec une autre version de scikit-learn.

**Tests.** 50 tests, 91 % du code couvert :

| Fichier | Ce qui est vérifié |
|---|---|
| `test_incident_engine.py` | Le coordinateur avec le vrai modèle (résolution, mémoire, escalades, seconde cause, erreur de diagnostic), la page et le bouton de panne de la boutique |
| `test_incident_ml.py` | Variables, modèles, abstention, absence de fuite apprentissage/test, routes de l’agent RCAEval |
| `test_remediation.py` | Rejeu, bonne et mauvaise action, règle de rétablissement, services protégés |
| `test_incident_api.py` | Routes, persistance, refus des cibles externes, détection automatique, **attente d’autorisation puis réparation** |
| `test_incident_monitor.py` | Une alerte par épisode, réarmement |

**CI GitHub Actions** (`.github/workflows/ci.yml`) : tests et couverture, pipeline DVC complet avec les seuils, construction du paquet, démarrage du conteneur avec une panne programmée et `AUTO_REMEDIATION=1`, puis vérification par l’API que l’incident est résolu et que l’agent RCAEval répare un incident.

## 10. Répéter la démonstration

### Avant de commencer

```powershell
python -m uvicorn incident_api:app --host 127.0.0.1 --port 8000
```

ou avec Docker : `docker compose up --build --wait`. Ouvre deux onglets : le **tableau de bord** http://127.0.0.1:8000/ et la **mini-boutique** http://127.0.0.1:8100/.

### Déroulé pour un binôme (12 min de démo + 8 min de questions)

| Temps | Ce que vous montrez | Ce que vous dites |
|---|---|---|
| 0–2 min | Le problème et le schéma | « Une boutique de 12 services ralentit : lequel est malade, et de quoi ? » |
| 2–6 min | Boutique : « Processeur saturé » → Tableau de bord : alerte, type de panne détecté, « Autoriser l’agent à réparer » → résolu, ✓ vraie panne | Les 6 étapes, l’autorisation, la double vérification, la boutique redevient rapide |
| 6–8 min | Boutique : « Disque saturé (piège) » → l’agent se trompe, la vérification le voit, escalade | « Quand il se trompe, il ne prétend pas avoir réussi. » |
| 8–10 min | Onglet Agent entraîné : les 3 chiffres, panne n° 1 (juste), n° 4 (trop incertain, aucune action) | L’examen sur 60 pannes jamais vues, 88 % contre 45 % |
| 10–12 min | MLflow ou `dvc metrics show`, puis les limites | Reproductibilité, choix du modèle, effet de l’action rejoué |
| 12–20 min | Questions | Chacun répond seul à au moins une question |

À trois : 15 + 10 min ; à quatre : 18 + 12 min. Ajoutez alors « Signal de sécurité » et « Panne qui persiste » depuis l’onglet Laboratoire.

### Démonstrations de secours

- **La boutique ne répond pas** : vérifier l’adresse dans le lien « Ouvrir la mini-boutique » du tableau de bord (si le port 8100 est pris, elle démarre ailleurs).
- **Pas de réseau, pas de Docker** : `python incident_lab.py --scenario slow` en ligne de commande montre toute la boucle.
- **Montrer l’évaluation** : `python evaluate_model.py --no-mlflow` affiche les 60 pannes de test avec la réponse de l’agent et celle des règles.

## 11. Questions de jury avec réponses

Répondez en trois temps : **réponse courte, preuve, limite**.

| Question | Réponse | Preuve |
|---|---|---|
| Quel problème résolvez-vous ? | Trouver le service et le type de panne responsables d’une lenteur, réparer avec autorisation, vérifier. | Démo, 6 étapes |
| Où est l’IA ? | Une forêt aléatoire entraînée sur 210 pannes réelles, qui classe chaque service en « sain » ou 6 pannes. | `train.py`, `models/diagnostic.joblib` |
| D’où viennent les données ? | RCAEval, publié par des chercheurs sur Hugging Face, licence MIT, version figée et vérifiée par empreintes. | `prepare_training.py`, manifeste |
| Comment savez-vous qu’il est bon ? | 60 pannes jamais vues : 88,3 % exacts contre 45 % pour les règles, 0 fausse alerte. | `metrics/test.json`, onglet Agent entraîné |
| N’avez-vous pas triché en testant sur ce qui a servi à apprendre ? | Non : découpage par système et par répétition, vérifié par le code ; validation croisée groupée par panne. | `split_cases`, test associé |
| Pourquoi une forêt aléatoire ? | Aussi précise que la régression logistique, mais 5,7 % de fausses alertes au lieu de 37,6 %. | `metrics/train.json`, MLflow |
| Pourquoi pas un LLM ? | Le problème est de lire des séries chiffrées de 12 services ; un classifieur entraîné est plus fiable, mesurable et gratuit à chaque appel. | Tableau des choix du rapport |
| Comment le modèle fonctionne-t-il sur une boutique qu’il n’a presque pas vue ? | Ses variables comparent avant/après et les services entre eux, sans leur nom. | `incident_ml.py` |
| Est-ce que l’agent répare vraiment ? | Le temps de réponse de la boutique est réel et redevient vraiment rapide. Les métriques des services, elles, sont rejouées. | Boutique, avant/après |
| Que se passe-t-il s’il se trompe ? | L’action est inutile, la vérification le voit (lenteur et métriques), il passe la main. 0 fausse réussite sur 60. | Panne « disque », `metrics/remediation.json` |
| Pourquoi demander une autorisation ? | Un agent ne doit pas modifier un système sans accord humain ; l’opérateur voit le diagnostic avant de décider. | `approval_required` |
| Que fait l’agent quand il doute ? | Sous 30 % de confiance, il n’agit pas et escalade. | Panne n° 4 |
| Pourquoi 3 mesures et 250 ms ? | 3 mesures évitent de réagir à un pic isolé ; 250 ms sépare nettement 30 ms et 550 ms. | `incident_monitor.py` |
| Pourquoi un score divisé par deux à la vérification ? | Sans cela, une mauvaise action sur une panne faible passait pour une réussite (2 cas). | `remediation.recovered` |
| Quelle est votre plus grosse erreur ? | Disque confondu avec mémoire (6/10 justes). Les journaux des services aideraient à les distinguer. | Tableau des erreurs |
| À quoi servent DVC et MLflow ? | DVC refait tout en une commande et ne relance que ce qui change ; MLflow garde la trace des modèles comparés. | `dvc.yaml`, MLflow |
| Comment garantissez-vous la qualité ? | 50 tests, 91 % de couverture, CI, seuils de promotion qui bloquent un mauvais modèle. | `ci.yml`, `params.yaml` |
| Quelles sont les limites ? | Effet de l’action rejoué ; test sur une application déjà vue (autres pannes) ; heure de panne connue ; disque difficile. | Chapitre 6 |
| Et pour la production ? | Tester sur un vrai déploiement, sur une application inconnue, et ajouter les journaux. | Perspectives du rapport |
| Quelle aide avez-vous utilisée ? | Des assistants de code (Codex puis Claude Code) ; expliquez vos apports et les vérifications que vous savez refaire. | Tests, commits, un cas choisi |

## 12. Fiche mémoire

- **Données** : RCAEval (Hugging Face, MIT), 270 pannes réelles, 3 applications, 6 types. **210** pour apprendre, **60** pour tester.
- **Modèle** : forêt aléatoire, 49 variables par service, choisie parmi 3 ; **88,3 %** exacts contre **45 %** pour les règles ; **0** fausse alerte.
- **Boucle** : sonde chaque seconde, alerte après **3** réponses **> 250 ms** ; 4 agents ; confiance minimale **0,3** ; **une** action ; vérification **HTTP + métriques**, score **divisé par 2**.
- **Action** : **52/60** réparées et vérifiées, **0** fausse réussite, les **7** erreurs rattrapées.
- **Démo** : boutique **8100** pour casser, tableau de bord **8000** pour autoriser et vérifier.
- **Qualité** : **50** tests, **91 %** de couverture, DVC, MLflow, Docker, CI.
- **Limites** : effet de l’action rejoué, disque/mémoire, application de test déjà vue, heure de panne connue.

## Annexe : commandes utiles

| Commande | Effet |
|---|---|
| `python -m uvicorn incident_api:app --port 8000` | Lance le tableau de bord, la boutique et la sonde |
| `$env:AUTO_REMEDIATION = "1"` | La sonde répare seule, sans autorisation |
| `$env:INCIDENT_DEMO_AFTER = "4"` | Déclenche la panne « sauvegarde » 4 s après le démarrage |
| `python incident_lab.py --scenario disk` | Un scénario en ligne de commande (`slow`, `healthy`, `unknown`, `security`, `persistent`, `disk`) |
| `python -m unittest -v` | Lance les 50 tests |
| `python -m dvc repro` | Rejoue tout le pipeline |
| `python evaluate_model.py --no-mlflow` | Détail des 60 pannes de test |
| `python evaluate_agent.py` | Mesure de la boucle d’action |
| `docker compose up --build --wait` | Lance l’application dans Docker |
