# Contrôles locaux du 30 décembre 2026

- .venv/bin/python -m pytest -q — 89 réussites, 11 avertissements, 32,96 s.
- .venv/bin/ruff check . et .venv/bin/ruff format --check . — succès, 107 fichiers formatés.
- .venv/bin/yamllint -c .yamllint.yaml . — succès.
- bash batch/demo.sh --verify — voir scoring-batch-2f942eaa32e0-checks.json et ses trois Jobs.

Le fichier scoring-batch-dd74c577103d.json documente le diagnostic initial.
Le Job a réussi, puis la comparaison a échoué sur le seuil du modèle
(0,3181818181818182 contre 0,3182 pour le run utilisé par l’API).
Les trois Jobs suivants lisent le seuil du run associé à la version résolue.
