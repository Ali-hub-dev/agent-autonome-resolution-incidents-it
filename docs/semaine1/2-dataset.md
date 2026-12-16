# Dataset et protocole

Rédaction et relecture à renseigner dans le [dossier de lancement](README.md).

La source est RCAEval de Luan Pham et coauteurs, révision `8b6c06a7a15bcecdbf70b611a13b789c5925dc17`. La fiche indique la licence MIT. RCAEval mesure la télémétrie de trois applications de test pendant des pannes injectées. [Source Hugging Face](https://huggingface.co/datasets/phamquiluan/RCAEval)

| Fichier | Données utilisées |
| --- | --- |
| `metrics.parquet` | Séries horodatées de CPU, mémoire, activité disque et latence p90 par service. |
| `logs.parquet` | Horodatage, nom du conteneur et message. Le moteur utilise le volume de messages non vides par fenêtre. |
| `inject_time.txt` | Heure d’injection utilisée comme heure d’alerte expérimentale. |
| `cases.parquet` | Identifiant, service responsable et panne de référence pour le calcul des scores. |

L’échantillon dans `data/sample/rcaeval/` contient 1 441 mesures et 113 758 lignes de journal. L’évaluation utilise cinq services et quatre types de panne. La première répétition sert à la mise au point. La deuxième sert à la confirmation avec les règles gelées. Chaque série compte 20 incidents. Les réponses officielles restent côté évaluateur. Les valeurs non finies sont écartées et une série avec trop peu de mesures entraîne une abstention.

Le corpus évalue le diagnostic après une alerte. Les mesures HTTP du laboratoire évaluent séparément la détection et la restauration. [Échantillon et provenance](../../data/sample/rcaeval/README.md)

## Données d’entraînement de l’agent

L’agent de diagnostic est entraîné sur la série RE2 complète de trois systèmes : 210 incidents pour l’apprentissage (RE2-SS, RE2-TT et la répétition 3 de RE2-OB) et 60 incidents de test (répétitions 1 et 2 de RE2-OB). Seuls `metrics.parquet` et `inject_time.txt` sont téléchargés, soit 540 fichiers et 113,7 Mo, vérifiés par SHA-256 dans `data/training_manifest.json`. Six incidents de test sont copiés dans `data/sample/rcaeval/` pour la démonstration dans le conteneur. [Détails](../agent-entraine.md)
