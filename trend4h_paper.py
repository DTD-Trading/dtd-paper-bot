import sys, os, time, json, csv, urllib.request
mode = sys.argv[1] if len(sys.argv) > 1 else "once"
HERE = os.path.dirname(os.path.abspath(__file__))

# Indicators copied unchanged from the DTD bot so the logic matches the Mac version.
def rsi(closes, period=14):
    if len(closes) < period + 1: return None
    gains = losses = 0
    for i in range(-period, 0):
        diff = closes[i] - closes[i-1]
        if diff > 0: gains += diff
        else: losses -= diff
    if losses == 0: return 100
    rs = (gains/period) / (losses/period)
    return 100 - (100 / (1 + rs))

def sma(vals, period):
    if len(vals) < period: return None
    return sum(vals[-period:]) / period

def ema(vals, period):
    if len(vals) < period: return None
    k = 2 / (period + 1)
    e = sma(vals[:period], period)
    for v in vals[period:]:
        e = v * k + e * (1 - k)
    return e

def adx_calc(highs, lows, closes, period=14):
    if len(closes) < period + 1: return 20
    trs, plus_dm, minus_dm = [], [], []
    for i in range(1, len(closes)):
        tr = max(highs[i]-lows[i], abs(highs[i]-closes[i-1]), abs(lows[i]-closes[i-1]))
        trs.append(tr)
        up = highs[i] - highs[i-1]
        down = lows[i-1] - lows[i]
        plus_dm.append(up if up > down and up > 0 else 0)
        minus_dm.append(down if down > up and down > 0 else 0)
    atr = sum(trs[-period:]) / period
    if atr == 0: return 20
    plus_di = 100 * (sum(plus_dm[-period:]) / period) / atr
    minus_di = 100 * (sum(minus_dm[-period:]) / period) / atr
    if plus_di + minus_di == 0: return 20
    dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di)
    return dx

def atr_calc(highs, lows, closes, period=14):
    if len(closes) < period + 1: return None
    trs = []
    for i in range(1, len(closes)):
        tr = max(highs[i]-lows[i], abs(highs[i]-closes[i-1]), abs(lows[i]-closes[i-1]))
        trs.append(tr)
    return sum(trs[-period:]) / period

class bot:  # same call names as the original bot module
    rsi = staticmethod(rsi); ema = staticmethod(ema)
    adx_calc = staticmethod(adx_calc); atr_calc = staticmethod(atr_calc)

class bt:   # settings copied from backtest.py
    PAIRS = ["BTC_USDT", "ETH_USDT", "SOL_USDT", "XRP_USDT", "LINK_USDT"]
    NOTIONAL = 582.0      # paper capital 1940 * 30%
    BE_TRIGGER = 0.5
    CUSHION = 0.0016

# PAPER ONLY. 4h trend breakout, stop 3 ATR / target 6 ATR, fee 0.16% round trip.
# Forward-only: it never backfills history, it starts from the last closed candle.
PAIRS = bt.PAIRS
STOP_M, TGT_M, FEE, SEC = 3.0, 6.0, 0.0016, 14400
STATE = os.path.join(HERE, "data", "trend4h_paper_state.json")
TRADES = os.path.join(HERE, "data", "trend4h_paper_trades.csv")
PIDF = os.path.join(HERE, "data", "trend4h_paper.pid")
COLS = ["opened_utc", "closed_utc", "pair", "side", "result", "entry", "exit",
        "pnl_pct_after_fee", "hours_held", "funding_rate_avg", "funding_est_pct", "pnl_pct_after_funding"]
fmt = lambda t: time.strftime("%Y-%m-%d %H:%M", time.gmtime(t))

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return json.loads(urllib.request.urlopen(req, timeout=20).read())

def candles(sym):
    now = int(time.time())
    d = get(f"https://contract.mexc.com/api/v1/contract/kline/{sym}?interval=Hour4&start={now - 130 * SEC}&end={now}").get("data") or {}
    by = {}
    for i, t in enumerate(d.get("time", [])):
        if t + SEC <= now:                       # closed candles only
            by[t] = [float(d[x][i]) for x in ("open", "high", "low", "close", "vol")]
    ts = sorted(by); k = {"time": ts}
    for n, x in enumerate(("open", "high", "low", "close", "vol")):
        k[x] = [by[t][n] for t in ts]
    return k

def funding(sym):
    try:
        return float((get(f"https://contract.mexc.com/api/v1/contract/funding_rate/{sym}").get("data") or {}).get("fundingRate"))
    except Exception:
        return None

def signal(k, j):
    if j < 59: return None
    sl = slice(j - 59, j + 1)
    h, l, c = k["high"][sl], k["low"][sl], k["close"][sl]
    price = c[-1]
    rv = bot.rsi(c); av = bot.adx_calc(h, l, c); at = bot.atr_calc(h, l, c)
    e20 = bot.ema(c, 20); e50 = bot.ema(c, 50)
    if not all([rv, e20, e50, at]) or av is None: return None
    hh = max(k["high"][j - 20:j]); ll = min(k["low"][j - 20:j])
    if av > 25:
        if e20 > e50 and price > hh: return "LONG", price, at
        if e20 < e50 and price < ll: return "SHORT", price, at
    return None

def step(pos, k, j):
    hi, lo = k["high"][j], k["low"][j]; long = pos["side"] == "LONG"
    if (long and lo <= pos["stop"]) or (not long and hi >= pos["stop"]):
        return ("BE" if pos["be"] else "LOSS"), pos["stop"]
    if (long and hi >= pos["tgt"]) or (not long and lo <= pos["tgt"]):
        return "WIN", pos["tgt"]
    half = abs(pos["tgt"] - pos["entry"]) * bt.BE_TRIGGER
    if not pos["be"] and ((long and hi >= pos["entry"] + half) or (not long and lo <= pos["entry"] - half)):
        pos["be"] = True
        pos["stop"] = pos["entry"] * (1 + bt.CUSHION) if long else pos["entry"] * (1 - bt.CUSHION)
    return None

def log_close(sym, pos, res, exit_p, close_ts):
    long = pos["side"] == "LONG"
    raw = (exit_p - pos["entry"]) / pos["entry"] if long else (pos["entry"] - exit_p) / pos["entry"]
    pnl = raw - FEE
    hours = (close_ts - pos["entry_ts"]) / 3600
    rates = [x for x in (pos.get("funding_open"), funding(sym)) if x is not None]
    avg = sum(rates) / len(rates) if rates else None
    est = avg * (hours / 8) * (1 if long else -1) if avg is not None else None
    after = pnl - est if est is not None else None
    new = not os.path.exists(TRADES)
    with open(TRADES, "a", newline="") as f:
        w = csv.writer(f)
        if new: w.writerow(COLS)
        w.writerow([fmt(pos["entry_ts"] + SEC), fmt(close_ts + SEC), sym, pos["side"], res,
                    f"{pos['entry']:.6g}", f"{exit_p:.6g}", f"{pnl*100:.4f}", f"{hours:.0f}",
                    "" if avg is None else f"{avg:.6f}", "" if est is None else f"{est*100:.4f}",
                    "" if after is None else f"{after*100:.4f}"])
    print(f"[4H PAPER] {sym} {pos['side']} closed {res} {pnl*100:+.2f}% after fee")

def process(sym, state):
    k = candles(sym)
    if len(k["time"]) < 70:
        print(f"{sym}: only {len(k['time'])} candles, skipping"); return
    last = state["last_ts"].get(sym)
    if last is None:
        state["last_ts"][sym] = k["time"][-1]
        print(f"{sym}: forward test starts after candle {fmt(k['time'][-1])} UTC"); return
    for j, t in enumerate(k["time"]):
        if t <= last: continue
        pos = state["open"].get(sym)
        if pos:
            r = step(pos, k, j)
            if r:
                log_close(sym, pos, r[0], r[1], t); state["open"].pop(sym)
        else:
            s = signal(k, j)
            if s:
                side, price, at = s; long = side == "LONG"
                state["open"][sym] = {
                    "side": side, "entry": price, "entry_ts": t, "be": False,
                    "stop": price - at * STOP_M if long else price + at * STOP_M,
                    "tgt": price + at * TGT_M if long else price - at * TGT_M,
                    "funding_open": funding(sym)}
                print(f"[4H PAPER] {sym} {side} opened @ {price:.6g}  stop {state['open'][sym]['stop']:.6g}  target {state['open'][sym]['tgt']:.6g}")
        state["last_ts"][sym] = t

def run_once():
    try: state = json.load(open(STATE))
    except Exception: state = {"last_ts": {}, "open": {}}
    for sym in PAIRS:
        try: process(sym, state)
        except Exception as e: print(f"{sym}: error {e!r}")
    json.dump(state, open(STATE + ".tmp", "w")); os.replace(STATE + ".tmp", STATE)

def summary():
    try: rows = list(csv.DictReader(open(TRADES)))
    except Exception: rows = []
    try: state = json.load(open(STATE))
    except Exception: state = {"open": {}}
    print(f"closed trades: {len(rows)}")
    if rows:
        p = [float(r["pnl_pct_after_fee"]) / 100 for r in rows]
        w = sum(r["result"] == "WIN" for r in rows); l = sum(r["result"] == "LOSS" for r in rows); b = sum(r["result"] == "BE" for r in rows)
        print(f"W/L/BE {w}/{l}/{b}   avg/trade {sum(p)/len(p)*100:+.3f}%   net on $582 notional {sum(p)*bt.NOTIONAL:+.2f} USD (after 0.16% fee)")
        f = [float(r["pnl_pct_after_funding"]) / 100 for r in rows if r["pnl_pct_after_funding"]]
        if f: print(f"after estimated funding ({len(f)} trades): avg {sum(f)/len(f)*100:+.3f}%   net {sum(f)*bt.NOTIONAL:+.2f} USD")
        for side in ("LONG", "SHORT"):
            q = [float(r["pnl_pct_after_fee"]) / 100 for r in rows if r["side"] == side]
            if q: print(f"  {side}: {len(q)} trades, net {sum(q)*bt.NOTIONAL:+.2f} USD")
    items = ["%s %s @ %.6g" % (s, v["side"], v["entry"]) for s, v in state["open"].items()]
    print("open now: " + (", ".join(items) if items else "none"))

def running():
    try:
        pid = int(open(PIDF).read()); os.kill(pid, 0); return pid != os.getpid()
    except Exception: return False

if __name__ == "__main__":
    if mode == "summary": summary()
    elif mode == "once": run_once()
    elif mode == "loop":
        if running(): print("already running"); sys.exit(0)
        open(PIDF, "w").write(str(os.getpid()))
        print(f"4h paper trader started {fmt(time.time())} UTC", flush=True)
        while True:
            try: run_once()
            except Exception as e: print(f"cycle error {e!r}", flush=True)
            time.sleep(900)
