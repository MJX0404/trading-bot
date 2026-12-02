"""
Bot de trading éducatif : backtest + simulation (paper trading)
================================================================

Stratégie : croisement de moyennes mobiles filtré par le RSI
  - ACHAT  : la moyenne courte (SMA 20) passe au-dessus de la longue (SMA 50)
             ET le RSI < 70 (on n'achète pas un actif déjà "surchauffé")
  - VENTE  : la moyenne courte repasse sous la longue
             OU stop-loss (-5 %) OU take-profit (+15 %)

Modes :
  python trading_bot.py backtest AAPL MSFT        -> teste la stratégie sur 5 ans d'historique
  python trading_bot.py paper AAPL MSFT NESN.SW   -> simule en direct avec un portefeuille fictif
  python trading_bot.py backtest --demo           -> test hors-ligne avec des données synthétiques

Aucun ordre réel n'est passé. Le portefeuille fictif est sauvegardé dans portefeuille.json.

Installation : pip install yfinance pandas numpy
"""

import argparse
import json
import os
import time
from dataclasses import dataclass, asdict
from datetime import datetime

import numpy as np
import pandas as pd

try:
    import yfinance as yf
except ImportError:
    yf = None


# --------------------------------------------------------------------------
# Paramètres de la stratégie (à modifier pour expérimenter)
# --------------------------------------------------------------------------
@dataclass
class Config:
    sma_courte: int = 20          # jours
    sma_longue: int = 50          # jours
    rsi_periode: int = 14
    rsi_max_achat: float = 70.0   # pas d'achat si RSI au-dessus
    stop_loss: float = 0.05       # vend si -5 % depuis l'achat
    take_profit: float = 0.15     # vend si +15 % depuis l'achat
    frais: float = 0.001          # 0.1 % de frais par transaction
    capital_initial: float = 10_000.0
    part_par_position: float = 0.25  # max 25 % du capital par action (mode paper)


# --------------------------------------------------------------------------
# Données
# --------------------------------------------------------------------------
def telecharger(ticker: str, periode: str = "5y", intervalle: str = "1d") -> pd.DataFrame:
    if yf is None:
        raise SystemExit("yfinance n'est pas installé : pip install yfinance")
    df = yf.download(ticker, period=periode, interval=intervalle, auto_adjust=True, progress=False)
    if df.empty:
        raise ValueError(f"Aucune donnée pour {ticker}")
    if isinstance(df.columns, pd.MultiIndex):  # nouvelles versions de yfinance
        df.columns = df.columns.get_level_values(0)
    return df[["Open", "High", "Low", "Close", "Volume"]].dropna()


def donnees_demo(n: int = 1250, graine: int = 42) -> pd.DataFrame:
    """Marche aléatoire avec tendance, pour tester sans internet."""
    rng = np.random.default_rng(graine)
    rendements = rng.normal(0.0004, 0.015, n)
    close = 100 * np.exp(np.cumsum(rendements))
    dates = pd.bdate_range(end=datetime.today(), periods=n)
    return pd.DataFrame({"Open": close, "High": close, "Low": close,
                         "Close": close, "Volume": 1_000_000}, index=dates)


# --------------------------------------------------------------------------
# Indicateurs et signaux
# --------------------------------------------------------------------------
def rsi(close: pd.Series, n: int) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    perte = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = gain / perte.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100)


def ajouter_indicateurs(df: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    df = df.copy()
    df["sma_c"] = df["Close"].rolling(cfg.sma_courte).mean()
    df["sma_l"] = df["Close"].rolling(cfg.sma_longue).mean()
    df["rsi"] = rsi(df["Close"], cfg.rsi_periode)
    return df.dropna()


def signal(prec: pd.Series, act: pd.Series, cfg: Config,
           prix_achat: float | None) -> str | None:
    """Renvoie 'ACHAT', 'VENTE' ou None pour la barre actuelle."""
    croise_haut = prec["sma_c"] <= prec["sma_l"] and act["sma_c"] > act["sma_l"]
    croise_bas = prec["sma_c"] >= prec["sma_l"] and act["sma_c"] < act["sma_l"]

    if prix_achat is None:  # pas en position
        if croise_haut and act["rsi"] < cfg.rsi_max_achat:
            return "ACHAT"
        return None

    perf = act["Close"] / prix_achat - 1
    if perf <= -cfg.stop_loss:
        return "VENTE"  # stop-loss
    if perf >= cfg.take_profit:
        return "VENTE"  # take-profit
    if croise_bas:
        return "VENTE"
    return None


# --------------------------------------------------------------------------
# Backtest
# --------------------------------------------------------------------------
def backtest(df: pd.DataFrame, cfg: Config, nom: str = "", jours: int = 0) -> dict:
    df = ajouter_indicateurs(df, cfg)
    if jours > 0:  # on garde l'historique pour les indicateurs, mais on ne joue que les N derniers jours
        debut = df.index[-1] - pd.Timedelta(days=jours)
        i0 = max(1, int(df.index.searchsorted(debut)))
        df = df.iloc[i0 - 1:]
    cash, qte, prix_achat = cfg.capital_initial, 0.0, None
    valeurs, trades = [], []

    for i in range(1, len(df)):
        prec, act = df.iloc[i - 1], df.iloc[i]
        prix = float(act["Close"])
        s = signal(prec, act, cfg, prix_achat)

        if s == "ACHAT":
            qte = cash * (1 - cfg.frais) / prix
            cash, prix_achat = 0.0, prix
            trades.append({"date": df.index[i], "type": "ACHAT", "prix": prix})
        elif s == "VENTE":
            cash = qte * prix * (1 - cfg.frais)
            trades.append({"date": df.index[i], "type": "VENTE", "prix": prix,
                           "perf": prix / prix_achat - 1})
            qte, prix_achat = 0.0, None

        valeurs.append(cash + qte * prix)

    equity = pd.Series(valeurs, index=df.index[1:])
    ventes = [t for t in trades if t["type"] == "VENTE"]
    max_dd = (equity / equity.cummax() - 1).min()
    bh = df["Close"].iloc[-1] / df["Close"].iloc[1] - 1

    res = {
        "actif": nom,
        "periode": f"{df.index[1].date()} -> {df.index[-1].date()}",
        "rendement_bot": equity.iloc[-1] / cfg.capital_initial - 1,
        "rendement_buy_and_hold": bh,
        "perte_max": max_dd,
        "nb_trades": len(ventes),
        "taux_gagnants": (np.mean([t["perf"] > 0 for t in ventes]) if ventes else 0.0),
        "capital_final": equity.iloc[-1],
    }
    return res


def afficher_resultat(r: dict) -> None:
    print(f"\n=== {r['actif']}  ({r['periode']}) ===")
    print(f"  Rendement du bot       : {r['rendement_bot']:+.1%}")
    print(f"  Acheter et garder      : {r['rendement_buy_and_hold']:+.1%}")
    print(f"  Perte max (drawdown)   : {r['perte_max']:.1%}")
    print(f"  Trades fermés          : {r['nb_trades']}  "
          f"(gagnants : {r['taux_gagnants']:.0%})")
    print(f"  Capital final          : {r['capital_final']:,.2f}")
    verdict = "bat" if r["rendement_bot"] > r["rendement_buy_and_hold"] else "ne bat PAS"
    print(f"  -> Le bot {verdict} la simple stratégie « acheter et garder ».")


# --------------------------------------------------------------------------
# Paper trading (simulation en direct, argent fictif)
# --------------------------------------------------------------------------
FICHIER = "portefeuille.json"


def charger_portefeuille(cfg: Config) -> dict:
    if os.path.exists(FICHIER):
        with open(FICHIER, encoding="utf-8") as f:
            return json.load(f)
    return {"cash": cfg.capital_initial, "positions": {}, "historique": []}


def sauver_portefeuille(p: dict) -> None:
    with open(FICHIER, "w", encoding="utf-8") as f:
        json.dump(p, f, indent=2, ensure_ascii=False)


def tour_paper(tickers: list[str], cfg: Config) -> None:
    p = charger_portefeuille(cfg)
    maintenant = datetime.now().strftime("%Y-%m-%d %H:%M")
    print(f"\n[{maintenant}] Analyse de {', '.join(tickers)}")

    valeur_totale = p["cash"]
    for t in tickers:
        try:
            df = ajouter_indicateurs(telecharger(t, "1y"), cfg)
        except Exception as e:
            print(f"  {t}: erreur ({e})")
            continue

        prec, act = df.iloc[-2], df.iloc[-1]
        prix = float(act["Close"])
        pos = p["positions"].get(t)
        s = signal(prec, act, cfg, pos["prix_achat"] if pos else None)

        if s == "ACHAT":
            budget = min(p["cash"], cfg.capital_initial * cfg.part_par_position)
            if budget > 10:
                qte = budget * (1 - cfg.frais) / prix
                p["cash"] -= budget
                p["positions"][t] = {"qte": qte, "prix_achat": prix}
                p["historique"].append({"date": maintenant, "ticker": t,
                                        "type": "ACHAT", "prix": prix, "qte": qte})
                print(f"  {t}: ACHAT fictif de {qte:.3f} à {prix:.2f}")
        elif s == "VENTE" and pos:
            montant = pos["qte"] * prix * (1 - cfg.frais)
            p["cash"] += montant
            perf = prix / pos["prix_achat"] - 1
            del p["positions"][t]
            p["historique"].append({"date": maintenant, "ticker": t, "type": "VENTE",
                                    "prix": prix, "perf": perf})
            print(f"  {t}: VENTE fictive à {prix:.2f} ({perf:+.1%})")
        else:
            etat = "en position" if pos else "attente"
            print(f"  {t}: rien ({etat}, prix {prix:.2f}, RSI {act['rsi']:.0f})")

        if t in p["positions"]:
            valeur_totale += p["positions"][t]["qte"] * prix

    sauver_portefeuille(p)
    perf = valeur_totale / cfg.capital_initial - 1
    print(f"  Valeur du portefeuille fictif : {valeur_totale:,.2f} ({perf:+.1%})")


# --------------------------------------------------------------------------
# Point d'entrée
# --------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description="Bot de trading éducatif (aucun ordre réel)")
    ap.add_argument("mode", choices=["backtest", "paper"])
    ap.add_argument("tickers", nargs="*", default=["AAPL"],
                    help="ex: AAPL MSFT NESN.SW (Nestlé) ^SSMI (SMI)")
    ap.add_argument("--demo", action="store_true", help="données synthétiques hors-ligne")
    ap.add_argument("--jours", type=int, default=0,
                    help="backtest : ne tester que les N derniers jours (ex: 30)")
    ap.add_argument("--intervalle", type=int, default=0,
                    help="paper : relancer toutes les N minutes (0 = un seul tour)")
    args = ap.parse_args()
    cfg = Config()

    if args.mode == "backtest":
        if args.demo:
            afficher_resultat(backtest(donnees_demo(), cfg, "DEMO", args.jours))
        for t in ([] if args.demo else args.tickers):
            try:
                afficher_resultat(backtest(telecharger(t), cfg, t, args.jours))
            except Exception as e:
                print(f"{t}: erreur ({e})")
    else:
        while True:
            tour_paper(args.tickers, cfg)
            if args.intervalle <= 0:
                break
            time.sleep(args.intervalle * 60)


if __name__ == "__main__":
    main()
