# Bot de trading – simulation de 30 jours (argent fictif)

Toutes les 10 minutes pendant les heures de bourse, GitHub lance `bot_30j.py` :
il regarde 14 titres (ETF QQQ, SPY, EWL, GLD + actions US et suisses),
achète ou vend **virtuellement** avec 10 000 CHF fictifs, et enregistre tout ici.

- `journal_30j.txt` : chaque achat / vente
- `portefeuille_30j.json` : état du portefeuille

Aucun ordre réel n'est passé.
