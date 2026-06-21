# multi_asset_bot

Eigenständiges Projekt (separat von NexusQuant), das 5 Märkte über 3
Strategien handelt:

| Symbol | Strategie | Timeframe |
|---|---|---|
| S&P 500 (SPX) | Mean Reversion (Z-Score vs. 20-MA) | M15 |
| Nasdaq 100 (NDX) | Mean Reversion (Z-Score vs. 20-MA) | M15 |
| Bitcoin (BTC) | Momentum Breakout (Donchian + EMA-Filter) | H1 |
| Gold (XAU) | Trend Following (EMA20/50-Crossover) | H4 |
| Öl / WTI | Trend Following (EMA20/50-Crossover) | H4 |

## Deployment auf einem VPS

> ⚠️ **Wichtig:** Das `MetaTrader5`-Python-Paket läuft **nur unter Windows** und
> benötigt ein **laufendes, eingeloggtes MT5-Terminal** auf derselben Maschine.
> Ein normaler Linux-VPS funktioniert **nicht**. Nutze einen **Windows-VPS**
> (oder ein Windows-Setup mit Wine). Für den Live-Betrieb auf dem Server startest
> du `main.py` (headless) — **nicht** `app.py` (das öffnet ein Desktop-Fenster und
> braucht eine grafische Oberfläche).

**Einrichtung auf dem Windows-VPS:**

```powershell
# 1. MetaTrader 5 installieren, Konto einloggen, Terminal laufen lassen
# 2. Repo klonen
git clone https://github.com/<DEIN-USER>/<REPO>.git
cd <REPO>

# 3. Virtuelle Umgebung + Abhängigkeiten
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 4. Zugangsdaten eintragen
copy .env.example .env
notepad .env          # MT5_LOGIN / MT5_PASSWORD / MT5_SERVER ausfuellen

# 5. (optional) Symbolnamen deines Brokers pruefen
python diagnose.py

# 6. Bot starten (headless)
python main.py
```

**Dashboard ansehen:** Die API bindet bewusst nur an `localhost:8765` (kein offener
Port nach aussen, da die Steuer-Endpunkte keine Authentifizierung haben). Greife
vom eigenen Rechner per **SSH-Tunnel** zu:

```bash
ssh -L 8765:localhost:8765 user@dein-vps      # dann http://localhost:8765/dashboard oeffnen
```

**Dauerbetrieb / Auto-Neustart:** Damit der Bot einen Reboot oder Crash uebersteht,
richte ihn als Dienst ein — z.B. mit dem Windows Task Scheduler (Trigger "Bei
Systemstart", Aktion `…\.venv\Scripts\python.exe main.py`, Arbeitsverzeichnis =
Projektordner) oder mit [NSSM](https://nssm.cc/).

**Sicherheit:** `.env` (Zugangsdaten) ist per `.gitignore` ausgeschlossen und darf
nie committet werden. Lege das Repo als **privat** an.

## Struktur

```
config.py      Symbole, Timeframes, Strategie-Zuordnung, Risiko-Parameter
indicators.py  EMA, ATR, Z-Score, Donchian - reines pandas/numpy, kein MT5
strategies.py  3 Strategie-Klassen, geben ein Signal (long/short/None) zurück
risk.py        Hard 1%-Stop + ATR-basierte Positionsgrösse (vereinfacht, für Backtests)
correlation.py Korrelationsfilter: blockt gleichgerichtetes Stacking in SPX/NDX/BTC
state.py       Live-Zustand des Bots (Positionen, Signale, Logs) - thread-safe, im RAM
api.py         Stdlib-only JSON-API (localhost:8765), liefert state.py ans Frontend
broker.py      MT5-Anbindung: Kurse holen, Equity, exakte Lot-Grösse, Orders senden
export_history.py  Lädt historische Bars aus MT5 und schreibt sie als CSV (für backtest.py)
main.py        Live-Loop: pollt jedes Symbol, handelt, aktualisiert state.py
backtest.py    Offline-Backtester pro Symbol, liest OHLC aus CSV
frontend/
  index.html   Dashboard - eine Datei, pollt die lokale API, Sample-Data als Fallback
```

## Setup

1. `pip install -r requirements.txt` (MetaTrader5-Paket läuft nur unter Windows,
   auf demselben Rechner wie dein MT5-Terminal/OANDA-Demo-Account)
2. `.env.example` zu `.env` kopieren, Login/Passwort/Server eintragen
3. **Wichtig:** In `config.py` jedes `mt5_symbol` gegen dein MT5 Market Watch
   prüfen. Bitcoin und Öl sind Platzhalter (`BTCUSD.pro`, `OIL.pro`) - die
   exakten Namen unterscheiden sich je nach Broker (z. B. `USOIL.pro`,
   `WTICOUSD`, `XTIUSD`). SPX/NDX/Gold sind aus deinem bestehenden
   NexusQuant-Setup übernommen, bitte trotzdem gegenchecken.
4. Live starten: `python main.py` - startet gleichzeitig die Dashboard-API
   auf `localhost:8765`
5. Dashboard öffnen: `frontend/index.html` direkt im Browser öffnen
   (Doppelklick reicht, keine Installation nötig). Pollt alle 4s die API.
   Ohne laufenden Bot zeigt es automatisch Beispieldaten mit Hinweis-Banner.
6. Historische Daten für den Backtest holen - direkt aus MT5, kein manueller
   Export nötig: `python export_history.py --all --bars 5000` (oder
   `--symbol SPX` für nur eines). Legt `data/spx_m15.csv`, `data/ndx_m15.csv`,
   `data/btc_h1.csv`, `data/xau_h4.csv`, `data/wti_h4.csv` an. Falls weniger
   Bars rauskommen als angefragt: in MT5 das jeweilige Chart öffnen, weiter
   zurückscrollen (lädt mehr Historie ins Terminal), dann nochmal exportieren.
7. Backtest: `python backtest.py --symbol SPX --csv data/spx_m15.csv --equity 10000`

   Output enthält jetzt auch `avg_win`, `avg_loss` und `ambiguous_exits_pct`.
   Letzteres zeigt, bei wie viel % der Trades Stop UND Ziel innerhalb derselben
   Kerze erreichbar waren - aus OHLC-Daten lässt sich nicht sagen, was zuerst
   passiert ist, der Backtester nimmt konservativ den Stop an. Ist dieser Wert
   hoch (z. B. >15-20%), kann die angezeigte Win-Rate die echte Performance
   unterschätzen - besonders relevant, seit Stop und Ziel bei Mean Reversion
   gleich weit auseinander liegen (`stop_target_ratio=1.0`) und damit öfter in
   derselben Kerze beide erreichbar sind als bei einem breiten 1%-Stop vorher.

## Korrelationsfilter (neu)

Risk-On-Gruppe per Default: SPX, NDX, BTC (`correlation.RISK_ON_GROUP`). Bevor
ein neuer Trade in einem dieser Symbole eröffnet wird, prüft der Bot: ist ein
anderes Mitglied der Gruppe bereits in dieselbe Richtung offen, UND liegt die
rollierende Korrelation der letzten 50 Returns ≥ 0.70 (`CORRELATION_THRESHOLD`)?
Falls ja, wird der neue Trade geblockt und im Audit-Log vermerkt - genau das
Verhalten aus dem Referenz-Dashboard ("SPX + NDX both long → blockt neue
Risk-On-Trades"). Gold und Öl sind bewusst nicht in der Gruppe, da unkorreliert.

Hinweis zur Genauigkeit: Die Korrelation wird auf den letzten N geschlossenen
Kerzen jedes Symbols berechnet, positionsbasiert ausgerichtet (nicht nach
Timestamp). Für SPX/NDX (beides M15) ist das exakt, für BTC (H1) eine
Annäherung - für ein persönliches Tool ausreichend, aber kein Ersatz für eine
zeitlich exakt ausgerichtete Korrelationsberechnung.

## Tägliches Verlust-Limit (neu)

`config.DAILY_LOSS_LIMIT_PCT` (Default 5 %): sobald das Equity seit Tagesstart
um diesen Prozentsatz gefallen ist, eröffnet der Bot für den Rest des
Laufs keine neuen Trades mehr (offene Positionen laufen über ihren Stop weiter).

## Dashboard

Das Frontend ist bewusst eine einzelne, abhängigkeitsfreie HTML-Datei (vanilla
JS, kein Build-Schritt) mit 5 Tabs:

- **Overview** - Kennzahlen-Leiste, aktive Signale (offene Positionen +
  "Scanning"-Watchlist bei Mean Reversion), heutiges Trade-Log
- **Positions & Risk** - Risiko-Tabelle (Entry/Stop/Current/Distance/Status),
  Volatility-adjusted Sizing pro Symbol (ATR, % of price), Exposure-Breakdown
  nach Asset-Klasse
- **Correlation** - aktuelle paarweise Korrelationen der Risk-On-Gruppe,
  Blocking/Allowed-Status, zuletzt geblockte Trades
- **Audit Log** - vollständiger, zeitgestempelter Event-Log
- **Digest** - kurze, aus den Live-Daten generierte Morgen-/Abend-Zusammenfassung

Läuft komplett lokal: `api.py` ist ein reiner stdlib-HTTP-Server (kein FastAPI/
Flask nötig, keine neue Dependency), das Frontend pollt `localhost:8765`.
Ohne laufenden Bot zeigt es automatisch realistische Beispieldaten, damit die
Seite nie leer aussieht.

## Entry-Bestätigung & Parameter-Sweep für Mean Reversion (neu)

Zwei neue Werkzeuge, um SPX/NDX systematisch zu verbessern statt zu raten:

- **`require_confirmation` (Default `False`)** in den `mean_reversion`-Params:
  statt sofort bei 1.8σ einzusteigen, wartet die Strategie, bis die Umkehr
  sich zeigt - die letzten `confirmation_lookback` Bars müssen die Schwelle
  erreicht haben, UND der aktuelle Bar muss zeigen, dass der Z-Score sich
  schon wieder Richtung 0 bewegt. Weniger Signale, aber potenziell bessere
  Einstiege (nicht mehr genau im Moment der stärksten Gegenbewegung).
- **`sweep.py`**: testet ein Raster aus `ma_period` / `entry_z` /
  `stop_target_ratio` / `require_confirmation`-Kombinationen auf einem
  Train/Test-Split. Eine Kombination gilt nur als `ROBUST`, wenn sie in
  **beiden** Perioden profitabel ist UND in beiden Perioden mindestens
  `MIN_TRADES_PER_PERIOD` (Default 15) Trades hatte - sonst ist
  "profitabel" nur Zufall bei kleiner Stichprobe (genau das Problem, das
  wir bei den ursprünglichen 4-8-Trade-Ergebnissen für BTC/XAU hatten).

  ```
  python sweep.py --symbol SPX --csv data/spx_m15.csv --equity 1000
  python sweep.py --symbol NDX --csv data/ndx_m15.csv --equity 1000
  ```

  Dauert ein paar Minuten (96 Kombinationen x Train+Test). Schreibt alle
  Ergebnisse zusätzlich nach `data/spx_m15_sweep_results.csv` zum
  selbst Durchstöbern. Findet er eine robuste Kombination, die Werte aus
  `ma_period`/`entry_z`/`stop_target_ratio`/`confirmation` in `config.py`
  für SPX/NDX übernehmen.

## Phase 1: statisches SL/TP, Multi-Timeframe-Entries (neu)

Ziel: erst zeigen, dass der reine Entry eine Edge hat, bevor Trailing/Breakeven
dazukommt (Phase 2, noch nicht gebaut).

- **Momentum Breakout (BTC) & Trend Following (Gold/Öl)** haben jetzt ein
  **festes** Ziel statt offen zu laufen: `take_profit_r` (Default 1.5) =
  Vielfaches des harten 1%-Stops. Alle 5 Strategien sind damit vergleichbar:
  fixer Stop, fixes Ziel, kein Trailing.
- **Multi-Timeframe-Filter:** `htf_rule` (z. B. `"4h"`) lässt die Strategie
  nur Trades in Richtung des höheren Timeframes nehmen. Der höhere Timeframe
  wird per Resampling aus denselben Daten berechnet (kein zweiter Datensatz
  nötig) - `indicators.resample_ohlc()` / `indicators.htf_trend_direction()`.
  Geprüft auf Lookahead-Freiheit: die Richtung an Bar i nutzt nur HTF-Kerzen,
  die zu diesem Zeitpunkt bereits geschlossen waren.
- **Gold & Öl laufen jetzt auf M15** (Entry-Trigger) **mit H4-Trendfilter**
  (Richtung), statt direkt auf H4 zu traden - mehr mögliche Setups pro Tag,
  passend zum Day-Trading-Ziel. **BTC bleibt auf H1**, bekommt aber ebenfalls
  einen 4H-Trendfilter.
- Warm-up-Fenster wurde entsprechend vergrössert (900 Bars in `backtest.py`,
  1500 Bars Live-Abruf in `main.py`), damit der H4-EMA50-Filter, aus M15-Daten
  resampled, genug Historie hat, bevor er greift.

**Wichtig:** weil sich der Timeframe für Gold/Öl geändert hat, ändern sich auch
die Export-Dateinamen: `export_history.py --all` erzeugt jetzt
`data/xau_m15.csv` und `data/wti_m15.csv` statt der alten `_h4`-Dateien - die
alten H4-CSVs nochmal exportieren/löschen und mit den neuen Pfaden backtesten.

## Volatilitätsproportionaler Stop bei Mean Reversion (neu)

SPX/NDX hatten das Problem, dass `avg_loss` 3-4x grösser war als `avg_win`,
weil der flache 1%-Stop fast immer viel weiter weg lag als das Ziel
(Rückkehr zum MA). Jetzt gilt für `mean_reversion`: Stop-Distanz =
`stop_target_ratio` (Default 1.0) x Ziel-Distanz - bei Default also exakt
symmetrisch, 1:1 Reward:Risk - **aber nie weiter als die globale 1%-Grenze**
(`config.HARD_STOP_PCT`). Bei ruhigen Phasen ist der Stop damit enger als
1%, bei extremen Ausschlägen greift weiterhin die 1%-Deckelung als
Sicherheitsnetz. `stop_target_ratio` ist pro Symbol in `config.py` einstellbar
(>1.0 = lockerer Stop als Ziel, <1.0 = enger als Ziel, beides weiterhin
bei 1% gedeckelt). Momentum Breakout und Trend Following sind davon nicht
betroffen - die behalten den flachen 1%-Stop, der dort schon funktioniert.

## Wie Stop-Loss und Positionsgrösse zusammenspielen

Das sind bewusst zwei getrennte Mechanismen, wie besprochen:

- **Stop-Loss:** immer hart 1 % vom Entry entfernt, bei jedem Trade, jedem
  Symbol, unabhängig von der Volatilität. Das ist der tatsächliche Stop,
  der an den Broker geschickt wird.
- **Positionsgrösse:** wird über den ATR (Average True Range, 14 Perioden)
  skaliert, sodass eine Bewegung von einem ATR auf jedem Symbol ungefähr
  1 % des Eigenkapitals kostet - ein ruhiges Symbol (enger ATR, z. B. Gold)
  bekommt dadurch eine grössere Position als ein wildes (weiter ATR, z. B.
  Bitcoin), bei gleichem Dollar-Risiko. Live nutzt `broker.calculate_lot_size()`
  dafür den echten Tick-Value/-Step aus MT5 (exakt, instrumentenspezifisch);
  `risk.position_size()` im Backtest ist eine vereinfachte Variante mit
  `contract_value_per_unit` als Annahme - per `--contract-value` pro
  Instrument anpassen, wenn du $-genaue Backtest-Resultate willst.

## Strategie-Logik im Detail

- **Mean Reversion (SPX/NDX):** Z-Score der Schlusskurse gegenüber dem
  20-Perioden-Mittelwert. Bei ≥ 1.8σ Abweichung → Long/Short Richtung
  Mittelwert. Take-Profit = der gleitende Mittelwert selbst.
- **Momentum Breakout (BTC):** Long, wenn der Preis über das 20-Bar-Hoch
  ausbricht UND EMA20 > EMA50 (Trendfilter); Short spiegelbildlich. Kein
  festes Kursziel - läuft offen, bis der Stop greift.
- **Trend Following (Gold/Öl):** klassischer EMA20/EMA50-Crossover, Signal
  genau auf der Kerze des Crossovers. Ebenfalls kein festes Kursziel.

## Ein Punkt, den du aus NexusQuant schon kennst

Bei NexusQuant hat sich gezeigt, dass die scheinbare Profitabilität von
US100 eher am Trailing-Stop-Management lag als an der Entry-Qualität. Die
beiden Strategien hier ohne festes Ziel (Momentum Breakout, Trend Following)
haben aktuell **nur** den harten 1 %-Stop - keinen Trailing-Stop. Das ist
bewusst minimal gehalten, aber wahrscheinlich der erste Hebel, den du nach
dem ersten Backtest-Durchlauf ziehen willst, falls die Ergebnisse schwach
ausfallen.

## Offene Punkte / nächste Schritte

- [ ] Bitcoin- und Öl-Symbolnamen in `config.py` aus MT5 bestätigen
- [ ] `contract_value_per_unit` pro Instrument für genaue Backtests klären
- [ ] Historische OHLC-CSVs für alle 5 Symbole besorgen/exportieren
- [ ] Optional: Trailing-Stop für Breakout/Trend-Following ergänzen
- [x] Korrelationsfilter (SPX+NDX/BTC gleichzeitig long blocken) - eingebaut
- [x] Live-Dashboard mit Risk-Engine-Ansicht - eingebaut (`frontend/index.html`)

backtest symbols :
python backtest.py --symbol SPX --csv data/spx_m15.csv --equity 1000
python backtest.py --symbol NDX --csv data/ndx_m15.csv --equity 1000
python backtest.py --symbol BTC --csv data/btc_h1.csv --equity 1000
python backtest.py --symbol XAU --csv data/xau_m15.csv --equity 1000
python backtest.py --symbol WTI --csv data/wti_m15.csv --equity 1000