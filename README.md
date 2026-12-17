# GoldBot – algoritmické obchodovanie zlata (DEMO)

Bot na backtesting a **simulované (paper) obchodovanie** zlata s webovým rozhraním a prepojením na Claude AI.
Nikdy neobchoduje so skutočnými peniazmi – všetky obchody prebiehajú na lokálnom demo účte.

## Spustenie (Windows) – jeden súbor

1. Na GitHube kliknite **Code → Download ZIP** a ZIP rozbaľte (napr. na Plochu).
2. Dvojklik na **`Spustit GoldBot.bat`**.

Súbor sám nájde alebo nainštaluje Python 3.12, pri prvom spustení nainštaluje knižnice (1–3 min),
spustí bota a otvorí prehliadač na **http://127.0.0.1:8000**. Ďalšie spustenia trvajú pár sekúnd.
Bota ukončíte zatvorením čierneho okna.

Ak Windows zobrazí „Windows ochránil váš počítač“, kliknite **Ďalšie informácie → Spustiť aj tak**.

Tokeny pre RoboForex a kľúč pre Claude zadáte priamo v aplikácii v záložke **Nastavenia**
(uložia sa len na vašom počítači do súboru `.env`).

macOS / Linux: `./run.sh`

## Čo bot vie

| Časť | Popis |
|---|---|
| **Dáta** | Yahoo Finance zadarmo: `GC=F` (futures na zlato), `MGC=F`, `GLD`, `IAU`. Intervaly 1d (od 2000), 1h (2 roky), 30m/15m/5m (60 dní). `synthetic` = testovacie dáta bez internetu. |
| **Stratégie** | 8 stratégií v 4 rodinách (nižšie). |
| **Backtest** | Pozícia z baru *t* sa uplatní až od *t+1* (bez pohľadu do budúcnosti), poplatky + sklz, long/short, páka, cielenie volatility. Metriky: CAGR, Sharpe, Sortino, max. prepad, Calmar, úspešnosť, profit factor, porovnanie s buy & hold. |
| **Walk-forward** | Parametre sa optimalizujú na minulom okne (3 roky) a testujú na nasledujúcom (1 rok); krivka je len z out-of-sample úsekov. |
| **Demo trading** | Režim *Live* (každých N sekúnd nové dáta z Yahoo a úprava pozície) alebo *Replay* (prehrá históriu bar po bare). Stav sa ukladá do `data/paper_state.json`. |
| **Claude AI** | Zhodnotenie backtestu, chat s kontextom (trh, backtest, demo účet), AI signál LONG/SHORT/FLAT a stratégia „Claude AI“, kde o pozícii na demo účte rozhoduje Claude. |

### Stratégie

| Kľúč | Rodina | Myšlienka |
|---|---|---|
| `donchian` | Trend | Prieraz 55-barového kanála, výstup na 20-barovom (Turtle). |
| `ema_cross` | Trend | EMA 50 / 200. |
| `tsmom` | Trend | Time-series momentum (Moskowitz, Ooi, Pedersen 2012), priemer 1/3/6/12-mesačných horizontov. |
| `supertrend` | Trend | ATR pásma Supertrend. |
| `rsi2` | Mean reversion | Connorsova RSI(2) s filtrom SMA200. |
| `bollinger` | Mean reversion | Z-skóre / Bollinger s filtrom ADX (iba bočný trh). |
| `ml_gbm` | Strojové učenie | Gradient boosting (scikit-learn), postupne pretrénovaný (walk-forward) na 20 technických črtách. |
| `ensemble` | Kombinácia | Priemer donchian + tsmom + supertrend + rsi2. |

## Demo účet na RoboForex

Bot vie posielať príkazy na **demo účet RoboForex** dvoma spôsobmi. V záložke *Demo trading* vyberte „Kde obchodovať“.
Adaptér pri pripojení overí typ účtu a **reálny účet odmietne** (bot sa zastaví).

### A) R StocksTrader – REST API (odporúčané, funguje na Windows/Mac/Linux)
1. Prihláste sa do webového terminálu R StocksTrader a otvorte si **demo účet**.
2. Vpravo hore *Settings → API integration* → skopírujte **API token**.
3. V aplikácii v záložke **Nastavenia** vložte token (voliteľne aj ID demo účtu; prázdne = prvý demo účet).
4. V záložke *Demo trading* vyberte R StocksTrader, dajte **Otestovať pripojenie** a **Nájsť ticker zlata**; nájdený ticker zapíšte v Nastaveniach.

### B) MetaTrader 5 (iba Windows)
1. Nainštalujte RoboForex MT5, prihláste sa na demo účet (server napr. `RoboForex-Demo`).
2. V záložke **Nastavenia** vyplňte číslo účtu, heslo, server a prípadne symbol (napr. `XAUUSD` alebo s príponou).
3. Terminál MT5 musí bežať a mať povolené *Algo Trading*.

Poznámky: signály stratégií sa počítajú z dát Yahoo (`GC=F` futures), príkazy idú na nástroj brokera (spot XAUUSD) – ceny sa mierne líšia.
Veľkosť pozície = cieľová expozícia × equity demo účtu, zaokrúhlená na minimálny krok objemu. V MT5 bot spravuje iba svoje pozície (magic 4242001).
Tlačidlo **Zavrieť pozície** zatvorí pozície bota v zlate.

## Štruktúra

```
goldbot/
  data.py         načítanie dát (Yahoo, CSV, synthetic)
  indicators.py   indikátory (RSI, ATR, ADX, Supertrend …)
  strategies.py   stratégie + register
  backtest.py     backtest, metriky, walk-forward
  paper.py        demo účet a slučka bota
  brokers/        RoboForex: R StocksTrader REST + MetaTrader 5 (iba demo)
  claude_ai.py    prepojenie s Claude (Anthropic API)
  server.py       FastAPI (REST API)
web/              rozhranie (HTML/CSS/JS, grafy TradingView Lightweight Charts)
tests/            testy (vrátane testu, že stratégie nevidia do budúcnosti)
```

Testy: `.venv/bin/python -m pytest -q`

## Upozornenie

Výsledky backtestu nezaručujú budúce výnosy. Yahoo dáta pre futures môžu byť oneskorené ~10–15 min. Projekt slúži na vzdelávanie a experimenty.
