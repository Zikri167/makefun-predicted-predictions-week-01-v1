#!/usr/bin/env python3
"""Calm-carry paper-trading bot for predicted-predictions-week-01.

Idea in one line: under MPPM with gamma=10, a small steady gain beats a
big swingy one, so this bot buys the near-certain side of liquid
prediction markets in many small slices, holds toward resolution, and
bails out fast when a thesis breaks.  Stdlib only, no embedded secrets.

Environment:
  PREDICTED_API_KEY   bearer key for predicted.gg (required live)
  RACE_COMMIT8        8 hex chars tagging every order mf1.<commit8>.<n>
  BOT_STATE           state JSON path (default ./bot-state.json)
  PREDICTED_API_URL   API base (default https://api.predicted.gg)
  INSTRUMENTS_FILE    optional local instrument list (dry-run / offline)

Modes: --once (default), --status, --flatten, --dry-run.
"""

import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
GAMMA_URL = "https://gamma-api.polymarket.com/markets"
CLOB_BOOKS_URL = "https://clob.polymarket.com/books"
FLATTEN_AFTER = datetime(2027, 1, 2, 21, 30, tzinfo=timezone.utc)
TIER_A_END = datetime(2027, 1, 3, 12, 0, tzinfo=timezone.utc)

# --- strategy knobs -------------------------------------------------------
MIN_MID = 0.88
MAX_MID = 0.995
MAX_SPREAD = 0.012
MIN_LIQUIDITY = 30000.0
MIN_VOLUME24 = 15000.0
TIER_A_WEIGHT = 0.024          # of equity, per name
TIER_B_WEIGHT = 0.014
TIER_B_MIN_MID = 0.93
CLUSTER_CAP = 0.09             # of equity, per correlation cluster
GROSS_CAP = 0.55               # of equity, all names together
MAX_NAMES = 28
MIN_TRADE_USD = 700.0
MIN_TRADE_FRAC = 0.007
MAX_ORDER_FRAC = 0.20
MAX_ASK = 0.996
EXIT_DROP = 0.07               # mid fell this far below entry: thesis broke
EXIT_FLOOR = 0.80
TAKE_PROFIT_MID = 0.9985
DD_HALVE = 0.025               # drawdown from peak: halve targets
DD_FLATTEN = 0.04              # drawdown from peak: flatten, stop buying

# Keyword clusters: names sharing a theme share one risk budget, because
# ten "different" Cuba markets are really one bet.
CLUSTERS = {
    "cuba": ("cuba", "cuban", "havana"),
    "iran": ("iran", "tehran", "khamenei"),
    "israel": ("israel", "netanyahu", "gaza", "hamas"),
    "bitcoin": ("bitcoin", "btc"),
    "crypto": ("ethereum", "solana", "crypto", "xrp", "dogecoin"),
    "fed": ("fed ", "federal reserve", "interest rate", "rate cut",
            "rate hike", "powell"),
    "france": ("french", "france", "macron", "le pen"),
    "ukraine": ("ukraine", "ukrainian", "zelensky", "kyiv"),
    "russia": ("russia", "russian", "putin", "moscow"),
    "venezuela": ("venezuela", "maduro", "caracas"),
    "trump": ("trump",),
    "china": ("china", "chinese", "taiwan", "xi jinping", "beijing"),
    "korea": ("korea", "kim jong"),
    "election-us": ("senate", "house of representatives", "midterm",
                    "governor", "congress"),
    "ai": ("openai", "chatgpt", "artificial intelligence", "agi"),
    "space": ("spacex", "starship", "nasa", "moon landing"),
}


class ApiError(Exception):
    """predicted.gg answered with HTTP >= 400."""


# Optional transport override.  When set, every predicted.gg request goes
# through this callable instead of urllib: it receives
# (method, url, headers_dict, body_bytes_or_None) and must return the
# decoded JSON dict.  Useful where urllib truncates big chunked replies.
TRANSPORT = None


def _urllib_json(method, url, headers, body, timeout=30):
    req = urllib.request.Request(url, data=body, headers=headers,
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise ApiError("HTTP %d %s %s" % (exc.code, url, detail))
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8"))


class PredictedClient:
    def __init__(self, base_url, api_key):
        self.base = base_url.rstrip("/")
        self.key = api_key

    def request(self, method, path, payload=None):
        url = self.base + path
        headers = {"User-Agent": USER_AGENT,
                   "Authorization": "Bearer " + self.key,
                   "Accept": "application/json"}
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if TRANSPORT is not None:
            result = TRANSPORT(method, url, headers, body)
            return result if isinstance(result, dict) else {}
        return _urllib_json(method, url, headers, body)

    def account(self):
        return self.request("GET", "/v1/account")

    def positions(self):
        data = self.request("GET", "/v1/positions")
        items = data.get("items") or data.get("positions") or []
        return [p for p in items if isinstance(p, dict)]

    def instruments(self):
        """All open prediction instruments, following cursor pagination."""
        out, cursor = [], None
        for _ in range(40):
            path = ("/v1/instruments?asset_class=prediction"
                    "&resolution_status=open&limit=500")
            if cursor:
                path += "&cursor=" + urllib.request.quote(str(cursor))
            data = self.request("GET", path)
            items = data.get("items") or data.get("instruments") or []
            out.extend(i for i in items if isinstance(i, dict))
            cursor = data.get("next_cursor") or data.get("cursor")
            if not data.get("has_more") or not cursor:
                break
        return out

    def place_order(self, payload):
        return self.request("POST", "/v1/orders", payload)


# --- state ----------------------------------------------------------------

class State:
    def __init__(self, path):
        self.path = path
        self.data = {"next_n": 1, "orders_sent": 0, "peak_equity": 0.0,
                     "entry_prices": {}, "last_cycle": None}
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    saved = json.load(fh)
                if isinstance(saved, dict):
                    self.data.update(saved)
            except (OSError, ValueError):
                pass

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2, sort_keys=True)
        os.replace(tmp, self.path)

    def allocate_tag(self, commit8):
        """Reserve the next order tag and persist BEFORE sending, so a
        crash mid-request can never cause an id to be reused."""
        n = int(self.data.get("next_n") or 1)
        self.data["next_n"] = n + 1
        self.save()
        return "mf1.%s.%d" % (commit8, n)


# --- Polymarket price discovery ------------------------------------------

def public_json(method, url, payload=None, timeout=30):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    return _urllib_json(method, url, headers, body, timeout=timeout)


def symbol_for(slug, side, token):
    """predicted.gg symbol for one side of a Polymarket slug."""
    name = re.sub(r"[^A-Z0-9]+", "_", slug.upper()).strip("_")
    suffix = "_%s.POLYMARKET" % side.upper()
    if len(name) + len(suffix) > 64:
        digest = hashlib.sha256(
            ("%s:%s" % (name, token)).encode("utf-8")).hexdigest()[:8].upper()
        keep = 64 - len(suffix) - 9
        name = name[:keep].rstrip("_") + "_" + digest
    return name + suffix


def parse_end_date(raw):
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None


def token_pair(market):
    raw = market.get("clobTokenIds") or market.get("positionIds")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if isinstance(raw, list) and len(raw) >= 2:
        return str(raw[0]), str(raw[1])     # YES token, NO token
    return None


def fetch_markets():
    markets = []
    for offset in range(0, 501, 100):
        url = ("%s?active=true&closed=false&order=volume24hr"
               "&ascending=false&limit=100&offset=%d" % (GAMMA_URL, offset))
        page = public_json("GET", url)
        if isinstance(page, list):
            markets.extend(m for m in page if isinstance(m, dict))
        if not page:
            break
    return markets


def _book_row(row):
    """(token, (best_bid, best_ask)) from one book object, or None."""
    if not isinstance(row, dict):
        return None
    token = str(row.get("asset_id") or row.get("token_id") or "")
    bids = [float(b["price"]) for b in row.get("bids") or []
            if isinstance(b, dict) and b.get("price") is not None]
    asks = [float(a["price"]) for a in row.get("asks") or []
            if isinstance(a, dict) and a.get("price") is not None]
    if token and bids and asks:
        return token, (max(bids), min(asks))
    return None


def fetch_books(token_ids):
    """token_id -> (best_bid, best_ask); one-sided books are dropped.

    Primary path is the batch POST /books endpoint.  That endpoint
    sometimes hangs instead of answering (observed 2026-12-27: every
    chunk timed out while single-book GETs answered instantly), so a
    failed chunk falls back to concurrent GET /book requests rather
    than aborting the whole cycle.
    """
    books = {}
    unique = sorted(set(token_ids))
    missing = []
    batch_dead = False
    for start in range(0, len(unique), 50):
        chunk = unique[start:start + 50]
        if batch_dead:
            missing.extend(chunk)
            continue
        payload = [{"token_id": t} for t in chunk]
        try:
            data = public_json("POST", CLOB_BOOKS_URL, payload, timeout=15)
        except Exception as exc:
            # One hang is enough evidence; do not burn 15s per chunk.
            batch_dead = True
            print("books batch failed (%s); falling back to single-book "
                  "GETs" % exc, file=sys.stderr)
            missing.extend(chunk)
            continue
        rows = data if isinstance(data, list) else data.get("books") or []
        for row in rows:
            parsed = _book_row(row)
            if parsed:
                books[parsed[0]] = parsed[1]
    if missing:
        from concurrent.futures import ThreadPoolExecutor

        def one(token):
            url = ("https://clob.polymarket.com/book?token_id="
                   + urllib.request.quote(token))
            try:
                return _book_row(public_json("GET", url, timeout=15))
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=16) as pool:
            for parsed in pool.map(one, missing):
                if parsed:
                    books[parsed[0]] = parsed[1]
    return books


def cluster_of(question):
    text = " " + (question or "").lower() + " "
    for name, words in CLUSTERS.items():
        if any(w in text for w in words):
            return name
    return "other:" + re.sub(r"[^a-z0-9]+", "-", text.strip())[:40]


# --- selection ------------------------------------------------------------

def build_candidates(markets, books, instruments, now):
    """Return (candidates, price_map).

    price_map: symbol -> dict(mid, bid, ask, end, question) for every
    matched side, used to manage positions already held.
    candidates: favourite-side entries passing the calm-carry filters.
    """
    by_symbol = {i.get("symbol"): i for i in instruments if i.get("symbol")}
    price_map, candidates = {}, []
    for market in markets:
        slug = market.get("slug") or ""
        pair = token_pair(market)
        if not slug or not pair:
            continue
        sides = {}
        for side, token in (("yes", pair[0]), ("no", pair[1])):
            symbol = symbol_for(slug, side, token)
            inst = by_symbol.get(symbol)
            if inst is None or token not in books:
                continue
            bid, ask = books[token]
            sides[side] = {"symbol": symbol, "bid": bid, "ask": ask,
                           "mid": (bid + ask) / 2.0, "inst": inst}
            price_map[symbol] = {
                "mid": (bid + ask) / 2.0, "bid": bid, "ask": ask,
                "end": parse_end_date(market.get("endDate")),
                "question": market.get("question") or inst.get("name") or "",
            }
        if len(sides) != 2:
            continue
        fav = max(sides.values(), key=lambda s: s["mid"])
        inst = fav["inst"]
        if not inst.get("tradable") or inst.get("close_only"):
            continue
        try:
            liquidity = float(market.get("liquidity") or 0)
            volume = float(market.get("volume24hr") or 0)
        except (TypeError, ValueError):
            continue
        mid = fav["mid"]
        if not (MIN_MID <= mid <= MAX_MID):
            continue
        if fav["ask"] - fav["bid"] > MAX_SPREAD:
            continue
        if liquidity < MIN_LIQUIDITY or volume < MIN_VOLUME24:
            continue
        end = parse_end_date(market.get("endDate"))
        if end is not None and end <= TIER_A_END:
            tier, base = "A", TIER_A_WEIGHT
        elif mid >= TIER_B_MIN_MID:
            tier, base = "B", TIER_B_WEIGHT
        else:
            continue
        carry = 1.0 - mid
        scale = min(1.3, max(0.7, carry / 0.05))
        days = 30.0
        if end is not None:
            days = max(0.5, (end - now).total_seconds() / 86400.0)
        candidates.append({
            "symbol": fav["symbol"], "mid": mid, "bid": fav["bid"],
            "ask": fav["ask"], "tier": tier, "weight": base * scale,
            "carry": carry, "carry_per_day": carry / days,
            "cluster": cluster_of(market.get("question")),
            "question": market.get("question") or "",
            "end": end, "liquidity": liquidity, "volume": volume,
        })
    candidates.sort(key=lambda c: (0 if c["tier"] == "A" else 1,
                                   -c["carry_per_day"]))
    return candidates, price_map


def allocate(candidates, equity, scale=1.0):
    """Trim candidate weights to cluster / gross / name-count caps."""
    targets, cluster_used, gross = {}, {}, 0.0
    for cand in candidates:
        if len(targets) >= MAX_NAMES or gross >= GROSS_CAP:
            break
        want = cand["weight"] * scale
        room = min(CLUSTER_CAP - cluster_used.get(cand["cluster"], 0.0),
                   GROSS_CAP - gross)
        weight = min(want, room)
        if weight < 0.002:
            continue
        targets[cand["symbol"]] = dict(cand, target_weight=weight,
                                       target_usd=weight * equity)
        cluster_used[cand["cluster"]] = (
            cluster_used.get(cand["cluster"], 0.0) + weight)
        gross += weight
    return targets, gross


# --- order plumbing -------------------------------------------------------

def send_order(client, state, commit8, side, symbol, notional=None, qty=None):
    tag = state.allocate_tag(commit8)
    payload = {"symbol": symbol, "asset_class": "prediction", "side": side,
               "type": "market", "time_in_force": "gtc",
               "client_order_id": tag}
    if side == "buy":
        payload["notional"] = "%.2f" % notional
    else:
        payload["qty"] = str(qty)
    resp = client.place_order(payload)
    state.data["orders_sent"] = int(state.data.get("orders_sent") or 0) + 1
    state.save()
    status = resp.get("status") or resp.get("state") or "sent"
    size = ("notional=%.2f" % notional) if side == "buy" else ("qty=%s" % qty)
    print("order %s %s %s %s -> %s" % (side, symbol, size, tag, status))
    return resp


def flatten(client, state, commit8, positions, dry_run=False):
    sent = 0
    for pos in positions:
        if pos.get("asset_class") != "prediction":
            continue
        symbol, qty = pos.get("symbol"), pos.get("qty")
        if not symbol or qty is None:
            continue
        if dry_run:
            print("plan sell %s qty=%s (flatten)" % (symbol, qty))
            sent += 1
            continue
        try:
            send_order(client, state, commit8, "sell", symbol, qty=qty)
            sent += 1
        except Exception as exc:            # one failure stops nothing
            print("sell %s failed: %s" % (symbol, exc), file=sys.stderr)
    return sent


# --- main cycle -----------------------------------------------------------

def load_instruments(client, dry_run):
    path = os.environ.get("INSTRUMENTS_FILE")
    if path:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            data = data.get("items") or data.get("instruments") or []
        return [i for i in data if isinstance(i, dict)]
    return client.instruments()


def run_cycle(client, state, commit8, dry_run=False):
    now = datetime.now(timezone.utc)
    equity, cash, positions = 100000.0, 100000.0, []
    try:
        account = client.account()
        equity = float(account.get("equity") or equity)
        cash = float(account.get("cash") or cash)
        positions = client.positions()
    except Exception as exc:
        if not dry_run:
            raise
        print("dry-run: account unreadable (%s); assuming equity 100000"
              % exc)
    held = {}
    for pos in positions:
        if pos.get("asset_class") == "prediction" and pos.get("symbol"):
            try:
                held[pos["symbol"]] = float(pos.get("qty") or 0)
            except (TypeError, ValueError):
                pass
    held = {s: q for s, q in held.items() if q > 0}

    peak = max(float(state.data.get("peak_equity") or 0.0), equity)
    state.data["peak_equity"] = peak
    drawdown = (peak - equity) / peak if peak > 0 else 0.0

    if now >= FLATTEN_AFTER:
        print("past flatten deadline; closing all prediction positions")
        sent = flatten(client, state, commit8, positions, dry_run)
        state.data["last_cycle"] = now.isoformat()
        state.save()
        print("summary equity=%.2f cash=%.2f positions=%d orders=%d total=%d"
              % (equity, cash, len(held), sent,
                 int(state.data.get("orders_sent") or 0)))
        return 0

    try:
        instruments = load_instruments(client, dry_run)
        markets = fetch_markets()
        tokens = []
        wanted = {i.get("symbol") for i in instruments}
        for market in markets:
            pair = token_pair(market)
            if not pair or not market.get("slug"):
                continue
            for side, token in (("yes", pair[0]), ("no", pair[1])):
                if symbol_for(market["slug"], side, token) in wanted:
                    tokens.append(token)
        books = fetch_books(tokens)
    except Exception as exc:
        print("price/instrument fetch failed, cycle aborted: %s" % exc,
              file=sys.stderr)
        return 1

    candidates, price_map = build_candidates(markets, books, instruments, now)
    print("candidates=%d instruments=%d markets=%d priced=%d"
          % (len(candidates), len(instruments), len(markets), len(price_map)))

    sent = 0
    entry_prices = state.data.setdefault("entry_prices", {})

    # 1) manage what we already hold, selected or not
    exiting = set()
    for symbol, qty in sorted(held.items()):
        info = price_map.get(symbol)
        if info is None:
            continue
        mid, end = info["mid"], info["end"]
        entry = entry_prices.get(symbol)
        reason = None
        if end is not None and end < now:
            if mid < 0.5:
                reason = "past endDate and mid<0.5"
        elif entry is not None and mid <= float(entry) - EXIT_DROP:
            reason = "thesis broke (mid %.3f vs entry %.3f)" % (mid, entry)
        elif mid < EXIT_FLOOR:
            reason = "mid below %.2f" % EXIT_FLOOR
        elif mid >= TAKE_PROFIT_MID:
            reason = "carry exhausted (mid %.4f)" % mid
        if reason is None:
            continue
        exiting.add(symbol)
        raw_qty = next((p.get("qty") for p in positions
                        if p.get("symbol") == symbol), str(qty))
        if dry_run:
            print("plan sell %s qty=%s (%s)" % (symbol, raw_qty, reason))
            sent += 1
            continue
        try:
            send_order(client, state, commit8, "sell", symbol, qty=raw_qty)
            sent += 1
            entry_prices.pop(symbol, None)
        except Exception as exc:
            print("sell %s failed: %s" % (symbol, exc), file=sys.stderr)

    # 2) drawdown brake
    if drawdown >= DD_FLATTEN:
        print("drawdown %.2f%% from peak; flattening, no new buys"
              % (drawdown * 100))
        rest = [p for p in positions if p.get("symbol") not in exiting]
        sent += flatten(client, state, commit8, rest, dry_run)
        state.data["last_cycle"] = now.isoformat()
        state.save()
        print("summary equity=%.2f cash=%.2f positions=%d orders=%d total=%d"
              % (equity, cash, len(held), sent,
                 int(state.data.get("orders_sent") or 0)))
        return 0
    scale = 0.5 if drawdown >= DD_HALVE else 1.0
    if scale < 1.0:
        print("drawdown %.2f%% from peak; targets halved, no new names"
              % (drawdown * 100))

    targets, gross = allocate(candidates, equity, scale=scale)
    current_value = {}
    for symbol, qty in held.items():
        info = price_map.get(symbol)
        mark = info["mid"] if info else float(entry_prices.get(symbol, 0.95))
        current_value[symbol] = qty * mark
    gross_now = sum(current_value.values())
    planned = 0.0

    # 3) buys toward target
    for symbol, cand in targets.items():
        if symbol in exiting:
            continue
        is_new = symbol not in held
        if scale < 1.0 and is_new:
            continue
        diff = cand["target_usd"] - current_value.get(symbol, 0.0)
        if diff < MIN_TRADE_USD or diff < MIN_TRADE_FRAC * equity:
            continue
        if cand["ask"] > MAX_ASK:
            continue
        room = GROSS_CAP * equity - gross_now - planned
        notional = min(diff, room, MAX_ORDER_FRAC * equity, max(cash, 0.0))
        if notional < MIN_TRADE_USD:
            continue
        notional = round(notional, 2)
        if dry_run:
            print("plan buy %s mid=%.4f ask=%.4f weight=%.2f%% "
                  "notional=%.2f tier=%s cluster=%s"
                  % (symbol, cand["mid"], cand["ask"],
                     cand["target_weight"] * 100, notional,
                     cand["tier"], cand["cluster"]))
            planned += notional
            sent += 1
            continue
        try:
            send_order(client, state, commit8, "buy", symbol,
                       notional=notional)
            planned += notional
            cash -= notional
            sent += 1
            if symbol not in entry_prices:
                entry_prices[symbol] = cand["mid"]
            state.save()
        except Exception as exc:
            print("buy %s failed: %s" % (symbol, exc), file=sys.stderr)

    state.data["last_cycle"] = now.isoformat()
    state.save()
    print("summary equity=%.2f cash=%.2f positions=%d gross_target=%.2f%% "
          "orders=%d total=%d"
          % (equity, cash, len(held), gross * 100, sent,
             int(state.data.get("orders_sent") or 0)))
    return 0


def main(argv):
    mode = "--once"
    for arg in argv[1:]:
        if arg in ("--once", "--status", "--flatten", "--dry-run"):
            mode = arg
        else:
            print("unknown argument: %s" % arg, file=sys.stderr)
            return 2
    dry_run = mode == "--dry-run"
    api_key = os.environ.get("PREDICTED_API_KEY") or ""
    commit8 = (os.environ.get("RACE_COMMIT8") or "").strip().lower()
    if not dry_run and not api_key:
        print("PREDICTED_API_KEY is required", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[0-9a-f]{8}", commit8):
        print("RACE_COMMIT8 must be 8 hex chars", file=sys.stderr)
        return 2
    client = PredictedClient(
        os.environ.get("PREDICTED_API_URL") or "https://api.predicted.gg",
        api_key or "dry-run")
    state = State(os.environ.get("BOT_STATE") or "bot-state.json")

    if mode == "--status":
        account = client.account()
        positions = client.positions()
        print("equity=%s cash=%s" % (account.get("equity"),
                                     account.get("cash")))
        for pos in positions:
            print("position %s qty=%s class=%s"
                  % (pos.get("symbol"), pos.get("qty"),
                     pos.get("asset_class")))
        print("positions=%d orders_sent=%d peak_equity=%.2f last_cycle=%s"
              % (len(positions), int(state.data.get("orders_sent") or 0),
                 float(state.data.get("peak_equity") or 0.0),
                 state.data.get("last_cycle")))
        return 0
    if mode == "--flatten":
        sent = flatten(client, state, commit8, client.positions())
        print("flatten sent=%d total=%d"
              % (sent, int(state.data.get("orders_sent") or 0)))
        return 0
    return run_cycle(client, state, commit8, dry_run=dry_run)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
