"""
Simulation de trading sur 30 jours, toutes les 10 minutes (ARGENT FICTIF).

Lancé automatiquement par le Planificateur de tâches Windows toutes les 10 minutes.
A chaque passage :
  - télécharge les cours en bougies de 5 minutes de la liste d'actions
  - n'agit que si une nouvelle bougie est apparue (bourse ouverte)
  - achète / vend virtuellement selon la stratégie de trading_bot.py
  - écrit tout dans journal_30j.txt et sauvegarde portefeuille_30j.json
Tout est compté en CHF (les actions US sont converties avec le cours USD/CHF).
Après 30 jours, il ne fait plus rien.

Voir le bilan à tout moment :  python bot_30j.py bilan
"""

import json
import os
import sys
from datetime import datetime, timedelta

os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.getcwd())

from trading_bot import Config, telecharger, ajouter_indicateurs, signal  # noqa: E402

ACTIONS = [
    # --- ETF (fonds qui suivent un indice ou une matière première) ---
    "QQQ",   # Nasdaq-100
    "SPY",   # S&P 500 (500 plus grandes entreprises US)
    "EWL",   # Suisse (grandes entreprises suisses, proche du SMI)
    "GLD",   # Or
    # --- Actions US ---
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "TSLA",
    # --- Actions suisses ---
    "NESN.SW", "NOVN.SW", "ROG.SW", "UBSG.SW",
]
DUREE_JOURS = 30
FICHIER = "portefeuille_30j.json"
JOURNAL = "journal_30j.txt"

CFG = Config(
    stop_loss=0.02,          # en intraday : on coupe à -2 %
    take_profit=0.04,        # et on encaisse à +4 %
    capital_initial=10_000.0,
    part_par_position=0.10,  # max 1 000 CHF par action
)


def log(msg: str) -> None:
    ligne = f"[{datetime.now():%Y-%m-%d %H:%M}] {msg}"
    print(ligne)
    with open(JOURNAL, "a", encoding="utf-8") as f:
        f.write(ligne + "\n")


def charger() -> dict:
    if os.path.exists(FICHIER):
        with open(FICHIER, encoding="utf-8") as f:
            return json.load(f)
    return {"debut": datetime.now().isoformat(timespec="minutes"),
            "cash": CFG.capital_initial, "positions": {}, "historique": [],
            "derniere_bougie": {}, "derniers_prix_chf": {}}


def sauver(p: dict) -> None:
    with open(FICHIER, "w", encoding="utf-8") as f:
        json.dump(p, f, indent=2, ensure_ascii=False)


def taux_usdchf() -> float:
    try:
        return float(telecharger("USDCHF=X", "5d", "1d")["Close"].iloc[-1])
    except Exception:
        return 0.80  # valeur de secours


def en_chf(ticker: str, prix: float, fx: float) -> float:
    return prix if ticker.endswith(".SW") else prix * fx


def valeur_portefeuille(p: dict) -> float:
    return p["cash"] + sum(pos["qte"] * p["derniers_prix_chf"].get(t, pos["cout_unitaire_chf"])
                           for t, pos in p["positions"].items())


def tour() -> None:
    if not os.path.exists(FICHIER):
        log(f"=== Simulation démarrée : {CFG.capital_initial:,.0f} CHF fictifs, "
            f"{len(ACTIONS)} actions, {DUREE_JOURS} jours ===")
    p = charger()
    debut = datetime.fromisoformat(p["debut"])
    if datetime.now() > debut + timedelta(days=DUREE_JOURS):
        if not p.get("termine"):
            p["termine"] = True
            sauver(p)
            log("=== Simulation de 30 jours terminée. Lance : python bot_30j.py bilan ===")
        return

    fx = taux_usdchf()
    actions_faites = 0
    for t in ACTIONS:
        try:
            df = ajouter_indicateurs(telecharger(t, "5d", "5m"), CFG)
        except Exception as e:
            log(f"{t}: erreur de téléchargement ({e})")
            continue
        if len(df) < 2:
            continue

        bougie = str(df.index[-1])
        if p["derniere_bougie"].get(t) == bougie:
            continue  # pas de nouvelle donnée (bourse fermée)
        p["derniere_bougie"][t] = bougie

        prec, act = df.iloc[-2], df.iloc[-1]
        prix = float(act["Close"])
        prix_chf = en_chf(t, prix, fx)
        p["derniers_prix_chf"][t] = prix_chf
        pos = p["positions"].get(t)
        s = signal(prec, act, CFG, pos["prix_achat"] if pos else None)

        if s == "ACHAT":
            budget = min(p["cash"], CFG.capital_initial * CFG.part_par_position)
            if budget >= 50:
                qte = budget * (1 - CFG.frais) / prix_chf
                p["cash"] -= budget
                p["positions"][t] = {"qte": qte, "prix_achat": prix,
                                     "cout_unitaire_chf": budget / qte}
                p["historique"].append({"date": datetime.now().isoformat(timespec="minutes"),
                                        "ticker": t, "type": "ACHAT", "montant_chf": budget})
                log(f"ACHAT  {t:8s} {qte:.3f} à {prix:.2f} ({budget:.0f} CHF)")
                actions_faites += 1
        elif s == "VENTE" and pos:
            recu = pos["qte"] * prix_chf * (1 - CFG.frais)
            gain = recu - pos["qte"] * pos["cout_unitaire_chf"]
            p["cash"] += recu
            del p["positions"][t]
            p["historique"].append({"date": datetime.now().isoformat(timespec="minutes"),
                                    "ticker": t, "type": "VENTE", "montant_chf": recu,
                                    "gain_chf": gain})
            log(f"VENTE  {t:8s} à {prix:.2f} -> {gain:+.2f} CHF")
            actions_faites += 1

    sauver(p)
    if actions_faites:
        v = valeur_portefeuille(p)
        log(f"Portefeuille : {v:,.2f} CHF ({v / CFG.capital_initial - 1:+.2%})")


def bilan() -> None:
    if not os.path.exists(FICHIER):
        print("Pas encore de simulation (portefeuille_30j.json introuvable).")
        return
    p = charger()
    fx = taux_usdchf()
    for t in list(p["positions"]):  # prix à jour pour les positions ouvertes
        try:
            prix = float(telecharger(t, "5d", "5m")["Close"].iloc[-1])
            p["derniers_prix_chf"][t] = en_chf(t, prix, fx)
        except Exception:
            pass

    v = valeur_portefeuille(p)
    ventes = [h for h in p["historique"] if h["type"] == "VENTE"]
    gagnants = [h for h in ventes if h["gain_chf"] > 0]
    jours = (datetime.now() - datetime.fromisoformat(p["debut"])).days

    print("\n========== BILAN DE LA SIMULATION ==========")
    print(f"Début            : {p['debut']}  ({min(jours, DUREE_JOURS)} / {DUREE_JOURS} jours)")
    print(f"Capital de départ: {CFG.capital_initial:,.2f} CHF")
    print(f"Valeur actuelle  : {v:,.2f} CHF")
    print(f"Gain / perte     : {v - CFG.capital_initial:+,.2f} CHF "
          f"({v / CFG.capital_initial - 1:+.2%})")
    print(f"Achats           : {sum(h['type'] == 'ACHAT' for h in p['historique'])}")
    print(f"Ventes           : {len(ventes)}  (gagnantes : {len(gagnants)})")
    if ventes:
        meilleur = max(ventes, key=lambda h: h["gain_chf"])
        pire = min(ventes, key=lambda h: h["gain_chf"])
        print(f"Meilleur trade   : {meilleur['ticker']} {meilleur['gain_chf']:+.2f} CHF")
        print(f"Pire trade       : {pire['ticker']} {pire['gain_chf']:+.2f} CHF")
    if p["positions"]:
        print("Positions ouvertes :", ", ".join(p["positions"]))
    print("=============================================")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "bilan":
        bilan()
    else:
        tour()
