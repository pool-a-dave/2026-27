# Pool de hockey 2026-27

Page mobile du pool : https://pool-a-dave.github.io/2026-27/

Les stats viennent de l'API de la LNH (api.nhle.com) et sont mises à jour chaque matin (vers 5 h, heure de l'Est) par la tâche GitHub Actions `.github/workflows/maj.yml` (script `maj.py`).

Règles : but = 2, passe = 1, gardien : victoire = 2, défaite en prolongation = 1,
blanchissage = 3, équipe = ses points au classement LNH.

## Échanges

Les échanges sont dans `echanges.json`. Le joueur qui sort garde les points de ses matchs
joués avant la date de l'échange; celui qui entre part de zéro à cette date. Les stats
arrêtées à la veille de chaque échange sont gardées dans `bases.json` (calculées une fois).
