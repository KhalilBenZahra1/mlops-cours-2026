# Scoring batch du Lab 10

Pour évaluer plusieurs demandes, déposer un CSV sur S3. Un Job Kubernetes
identifie le champion MLflow au départ, charge cette version et traite le fichier
par groupes de 256. S3 reçoit les scores et les rejets séparément.

## Démarrer sous WSL

Depuis le dépôt avec le socle existant, le fichier .env local du cours,
le jeu de test préparé, le secret s3-credentials dans mlflow, le bucket dvc-store,
le registre kind et l’image pipeline 1.2.0 disponibles, lancer

```bash
cd ~/mlops-cours-2026
kubectl --context kind-mlops-lab get nodes
kubectl --context kind-mlops-lab -n mlflow get svc mlflow
kubectl --context kind-mlops-lab -n storage get svc s3
test -s data/processed/test.csv && test -s .env
bash batch/demo.sh
```

Si le venv manque, exécuter `uv sync --locked`. Pour refaire les tests puis
la vérification complète avec l’API active, lancer

```bash
.venv/bin/python -m pytest -q
bash batch/demo.sh --verify
```

Le script prépare une copie des variables du fichier de test, injecte une durée
négative en dernière ligne et conserve le fichier source. Il ouvre temporairement
un port local aléatoire pour S3 et, pendant la comparaison, un pour le pod API.
Le Job utilise le DNS interne. Le script crée sa ConfigMap et son Job par exécution,
attend la fin, supprime sa ConfigMap et relit les deux sorties.
Le manifeste est un modèle pour le script. Régler le bucket, le préfixe de base,
la taille des morceaux et les ressources dans [job.yaml](job.yaml).

## Lire les résultats

Sous `s3://dvc-store/m10/batch-scoring/<job>/<lot>/`, retrouver

- `input.csv` avec en-tête UTF-8, séparateur virgule et toutes les features de
  dataset.yaml. Les colonnes supplémentaires sont ignorées.
- `results.csv` avec row_id (rang à partir de 1 hors en-tête), probability
  (risque de la classe positive), decision (1 dès le seuil atteint),
  model_version et timestamp UTC par morceau.
- `rejects.csv` avec row_id et reason. Une largeur incorrecte, une valeur vide,
  un nombre invalide ou hors bornes, une catégorie inconnue entraînent un rejet.

Les domaines viennent de gx/expectations/scoring_contract.json du Lab 3.
Les contrôles de cible et de volume d’entraînement ne s’appliquent pas à une
demande sans étiquette. Chaque anomalie est isolée même sous la tolérance du lot.
Un en-tête invalide ou des guillemets empêchant de découper le CSV font échouer le Job.
Seul un Job réussi avec bilan réconcilié valide la paire de fichiers.

Chaque exécution imprime son nom, ses compteurs et des exemples, puis conserve
un petit JSON dans [les preuves](../reports/m10/batch-scoring/).
En cas d’échec, le délai du Job est de 300 s et celui du script complet de 22 min.
Dans les 30 minutes suivant la fin, remplacer JOB par le nom affiché et lancer

```bash
kubectl --context kind-mlops-lab -n mlflow describe job JOB
kubectl --context kind-mlops-lab -n mlflow logs job/JOB
kubectl --context kind-mlops-lab -n mlflow get events --sort-by=.lastTimestamp | grep JOB
```

## Mesures locales du 30 décembre 2026

Champion v19, seuil 0,3182, un CPU maximum.

**Validation des lignes.** Une ligne acceptée est valide et reçoit un score,
quelle que soit la décision du modèle. Une ligne rejetée est invalide et ne reçoit
aucun score. Ces compteurs ne mesurent donc ni les accords ni les refus de crédit.

Dans la [démo](../reports/m10/batch-scoring/scoring-batch-2f942eaa32e0.json),
le script fixe volontairement `duration` à −1 mois pour la ligne 200 (hors en-tête).
Cette valeur numérique est inférieure au minimum de 0 mois du contrat du Lab 3
(intervalle autorisé de 0 à 116 mois inclus). Le motif inscrit dans `rejects.csv`
est `duration: type ou domaine`.

**Génération du [lot synthétique](../reports/m10/batch-scoring/scoring-batch-fabbad139982.json).**
Le script tire 20 000 lignes parmi les 200 de la démo, anomalie comprise, avec
`frame.sample(n=100 * len(frame), replace=True, random_state=42)`.
À chaque tirage, les 200 lignes restent disponibles. La ligne 200 a donc une
chance sur 200 de sortir à chaque fois. On attend 100 occurrences en moyenne.
Avec la graine 42 et cet ordre des données, elle apparaît 88 fois, ce qui explique
les 88 rejets. Le facteur ×100 porte sur la taille totale du fichier.

| Lot | Entrée | Acceptées | Rejets | Durée (s) | Lignes/s |
|---|---:|---:|---:|---:|---:|
| Démo 2f942eaa32e0 | 200 | 199 | 1 | 3,096 | 64,59 |
| Rejeu 6adfebd0eabc | 200 | 199 | 1 | 2,537 | 78,83 |
| Synthétique ×100 fabbad139982 | 20 000 | 19 912 | 88 | 7,797 | 2 565,15 |

Les durées incluent la résolution MLflow, le chargement et les transferts S3
dans le Job. Elles excluent l’initialisation Python, la création du pod et la
vérification locale. Une mesure par lot sur kind ne prédit pas les performances
en production. Le client de démonstration garde les données de test en mémoire.
Le Job borne sa mémoire par morceau et utilise le disque pour les sorties.

### Seuil de décision et test de régression

Au [premier essai](../reports/m10/batch-scoring/scoring-batch-dd74c577103d.json),
le batch lisait `0.3181818181818182` dans les métadonnées du modèle v19.
L’entraînement enregistre aussi ce seuil arrondi à quatre décimales dans le
paramètre du run MLflow. L’export ONNX utilise ce paramètre et l’API applique
donc `0.3182`. Une probabilité entre ces deux bornes, borne haute exclue, pouvait
donner une décision de 1 dans le batch et de 0 dans l’API.

Dans `src/scoring_batch.py`, `champion()` résout l’alias une fois, charge la
version numérique et lit `float(client.get_run(resolved.run_id).data.params["decision_threshold"])`.
Le Job échoue si le paramètre manque. Il ne recalcule ni n’arrondit le seuil.

Le test unitaire `tests/test_scoring_batch.py::test_pinned` vérifie la résolution
unique, la version chargée et la lecture du seuil du run associé. Le [contrôle
d’intégration](../reports/m10/batch-scoring/scoring-batch-2f942eaa32e0-checks.json)
de `bash batch/demo.sh --verify` appelle `compare()` et exige l’égalité exacte
des versions et des seuils renvoyés par l’API et le batch. Il détecte ainsi
l’écart initial même si les 20 décisions concordent. La tolérance numérique
ne s’applique qu’aux probabilités.

Les 20 premières lignes acceptées donnent 20 décisions identiques à l’API v19.
Écart absolu maximal de probabilité 5,98 × 10⁻⁸. La limite 10⁻⁴ reprend
packaging/app/verify_onnx.py pour les différences float32 ONNX et float64 sklearn.
Si les versions divergent, le script s’arrête avant les prédictions. Il faudra
alors comparer à une instance isolée exportée pour la même version.

## Cinq questions de soutenance

1. **Pourquoi un Job ?** Il finit après un fichier et utilise le cluster existant.
   Voir [ADR-0003](../docs/adr/0003-scoring-batch.md).
2. **Si le champion change ?** Une seule résolution de models:/scoring-model@champion
   fournit la version et le run. Le fichier entier garde ce couple.
3. **Comment détecter une ligne perdue ?** Le client vérifie les compteurs et
   retrouve chaque rang de 1 à N exactement une fois entre les deux CSV.
4. **Comment prouver le rejeu ?** Les empreintes SHA-256 des entrées et des
   sorties métier concordent, hors dates et mesures. Le seuil est comparé aussi.
5. **Pourquoi 88 rejets au lieu de 100 ?** Le tirage synthétique avec remise
   (graine 42) peut sélectionner la ligne invalide plus ou moins de 100 fois.
