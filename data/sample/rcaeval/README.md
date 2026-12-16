# Échantillon RCAEval — Online Boutique

Les fichiers de ce dossier ont été téléchargés depuis [RCAEval sur Hugging Face](https://huggingface.co/datasets/phamquiluan/RCAEval/tree/8b6c06a7a15bcecdbf70b611a13b789c5925dc17). Ils proviennent de la révision `8b6c06a7a15bcecdbf70b611a13b789c5925dc17`. La fiche du dataset indique la licence **MIT**. Le benchmark est publié par Luan Pham et ses coauteurs. [Publication RCAEval](https://doi.org/10.1145/3701716.3715290)

## Fichiers

| Fichier | Contenu |
| --- | --- |
| `cases.parquet` | Index officiel des 735 incidents. Contient le service d’origine, le type de panne et l’identifiant de chaque cas. |
| `re2ob_currencyservice_delay_3/metrics.parquet` | 1 441 points de mesure horodatés, dont des métriques de latence par service. |
| `re2ob_currencyservice_delay_3/logs.parquet` | 113 758 entrées de journal des conteneurs. |
| `re2ob_currencyservice_delay_3/inject_time.txt` | Horodatage Unix `1705706604`, qui sépare les mesures avant et après l’injection de la panne. |

Les quatre fichiers source totalisent **454 178 octets**. Les traces distribuées avec le cas restent accessibles dans le dépôt Hugging Face. [Fichiers du cas](https://huggingface.co/datasets/phamquiluan/RCAEval/tree/8b6c06a7a15bcecdbf70b611a13b789c5925dc17/re2ob_currencyservice_delay_3)

## Utilisation dans le projet 20

Les auteurs ont mesuré la télémétrie sur une application de test après avoir volontairement introduit une latence réseau. La cause de référence de ce cas est un **délai réseau sur `currencyservice`**. Le script d’évaluation peut comparer le service et la cause proposés par le moteur aux réponses dans l’index. Pour éviter de révéler ces réponses au moteur, transmets-lui les métriques et les journaux sous un identifiant neutre. Le nom du dossier et les colonnes `root_cause_service` et `fault` restent côté évaluation.

Cet échantillon permet de travailler sur la détection et le diagnostic. La correction et la vérification après action se démontrent sur le service de test du projet. Deux séries de vingt incidents RE2-OB se trouvent dans `data/evaluation/rcaeval/`. [Guide de l’évaluation](../../../README.md#3-évaluer-le-diagnostic-sur-20-incidents-rcaeval)

## Incidents de démonstration de l’agent entraîné

Sept dossiers `re2ob_*_[1-2]` contiennent `metrics.parquet` et `inject_time.txt` d’incidents du jeu de test, jamais vus à l’entraînement. Ils sont copiés dans l’image Docker et proposés dans le tableau de bord.

| Incident | Comportement attendu avec l’action autorisée |
| --- | --- |
| `checkoutservice_delay_1` | Diagnostic juste (les règles se trompaient), action, rétablissement vérifié |
| `currencyservice_cpu_1`, `emailservice_socket_1`, `recommendationservice_loss_1` | Diagnostic juste, action, rétablissement vérifié |
| `productcatalogservice_disk_1` | Disque lu comme mémoire : l’action est inefficace, la vérification le voit, escalade |
| `currencyservice_delay_1` | Panne attribuée à `frontend` : vérification échouée, escalade |
| `currencyservice_socket_1` | Confiance faible : aucune action, escalade |
