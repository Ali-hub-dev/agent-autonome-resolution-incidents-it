# Descriptif du projet 20

Rédaction et relecture à renseigner dans le [dossier de lancement](README.md).

Un service web lent dégrade le parcours des utilisateurs. L’opérateur doit repérer le début de la lenteur, reconnaître les signaux secondaires et vérifier qu’une correction rétablit effectivement le service. Le projet automatise ce parcours sur un serveur de test HTTP. Il traite une sauvegarde simulée qui dégrade le temps de réponse et consigne les cas qui demandent une intervention humaine.

| Fonction du MVP | Critère vérifiable |
| --- | --- |
| Détecter et diagnostiquer un incident | Trois réponses consécutives au-dessus de 250 ms déclenchent l’analyse des indices système, logs, réseau et sécurité. |
| Corriger et vérifier | Une sauvegarde identifiée et autorisée est mise en pause. Trois nouvelles réponses dans le seuil confirment le rétablissement. Un signal de sécurité ou un échec de vérification déclenche une escalade. |
| Consulter le résultat | Le tableau de bord montre les latences, la chronologie, les indices et le verdict. L’historique SQLite reste disponible après redémarrage. |

Le public cible est l’équipe d’exploitation. Le parcours de démonstration commence avec le serveur sain, attend la panne programmée, observe l’ouverture automatique et consulte l’incident dans l’historique. Le mécanisme de correction cible le serveur de test dédié. Le diagnostic hors ligne sur RCAEval fonctionne en lecture seule.
