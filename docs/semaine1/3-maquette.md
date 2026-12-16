# Maquette et architecture

Rédaction et relecture à renseigner dans le [dossier de lancement](README.md).

```mermaid
flowchart LR
  Serveur[Serveur HTTP de test] --> Sonde[Sonde continue]
  Sonde --> Coordinateur
  Coordinateur --> Indices[Agents système, logs, réseau et sécurité]
  Indices --> Diagnostic[Raisonnement et garde-fous]
  Memoire[(SQLite)] <--> Diagnostic
  Diagnostic --> Action[Pause de la sauvegarde]
  Action --> Serveur
  Coordinateur --> Verification[Mesures de vérification]
  Verification --> Memoire
  Memoire --> API[FastAPI]
  API --> Tableau[Tableau de bord]
```

### Vue du tableau de bord

| Zone | État avant l’incident | État après l’incident |
| --- | --- | --- |
| Surveillance | Service sain et dernière latence | Service sain après vérification |
| Historique | Liste des incidents existants | Nouvelle entrée « Lenteur détectée par le monitoring » |
| Détail | Invitation à choisir un incident | Verdict, graphique avant/après et journal dépliable |

```mermaid
flowchart TB
  subgraph Operation[Écran de surveillance]
    Statut[Surveillance active et dernière latence]
    Scenario[Choix de scénario pour une simulation manuelle]
    Liste[Historique et origine des incidents]
    Statut --> Liste
    Scenario --> Liste
  end
  subgraph Detail[Écran de détail]
    Verdict[Statut et origine de l’incident]
    Mesures[Latences médianes avant et après]
    Journal[Chronologie et détails dépliables]
    Verdict --> Mesures --> Journal
  end
  Liste --> Verdict
```

### Vue API

Swagger décrit le statut de la sonde, la liste des incidents et la lecture d’un détail. Une personne qui observe la démonstration peut rester dans l’interface de consultation pendant que la sonde et le coordinateur travaillent.
