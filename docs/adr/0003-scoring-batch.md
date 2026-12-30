# ADR-0003 — Exécuter le scoring de fichiers dans un Job Kubernetes

- **Statut :** proposé
- **Date :** 2026-12-30
- **Auteur(s) :** à renseigner lors de la PR
- **Relu par :** relecture en attente
- **Périmètre :** extension ext/batch-scoring
- **Liens :** [ADR-0001](0001-reutiliser-image-pipeline.md), [démo](../../batch/README.md). Issue et PR à venir.

## Contexte

On veut traiter un fichier de demandes sans saturer le service en ligne.
Le cluster héberge déjà MLflow et S3. La mémoire disponible est limitée.
Le champion peut changer pendant la lecture du fichier.

## Options envisagées

| Option | Avantage | Inconvénient |
|---|---|---|
| Job Kubernetes | Une seule tâche bornée avec les services locaux | Démarrage du pod |
| Pipeline KFP | Suivi de plusieurs étapes | Compilation et soumission pour une seule étape |
| Nouvel orchestrateur | Planification avancée | Installation et exploitation supplémentaires |
| Appel API par ligne | Client simple | Aller-retour par ligne, risque de changer de version |

## Décision

Un Job charge une seule fois la version résolue et le seuil du run.
Il réutilise l’image pipeline et reçoit le code et les contrats par ConfigMap.
Le traitement vectorisé par morceaux sépare les rejets et produit un bilan JSON.

## Conséquences

- **Positives :** aucune nouvelle infrastructure, aucune charge de scoring batch sur l’API.
- **Négatives / dette acceptée :** disque temporaire proportionnel aux sorties.
  En cas d’échec, reprendre le fichier entier sous un autre préfixe.
  Revoir ce choix si les fichiers dépassent le disque disponible ou exigent une reprise partielle.
- **Vérification :** lancer la démo complète, contrôler les identifiants, le rejeu,
  la comparaison ONNX et le débit du lot synthétique.
