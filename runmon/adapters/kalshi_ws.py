"""Optional sequenced-depth transport over the Kalshi WebSocket (orderbook_delta channel).

Used only when KALSHI_API_KEY_ID and KALSHI_PRIVATE_KEY_PATH are both set; never required, and the
key material is never printed or logged. The handshake needs API-key auth even for public channels.
This module is read-only: the only commands it can send are `subscribe` and `update_subscription`
(`get_snapshot`) for the market-data channel.

Verified against docs.kalshi.com (api_keys.md, quick_start_websockets.md, orderbook-updates.md):
  url        wss://external-api-ws.kalshi.com/trade-api/ws/v2
  headers    KALSHI-ACCESS-KEY, KALSHI-ACCESS-TIMESTAMP (ms), KALSHI-ACCESS-SIGNATURE
  signature  base64( sign( timestamp_ms + "GET" + "/trade-api/ws/v2" ) ), query string excluded;
             RSA keys: RSA-PSS, SHA-256, MGF1(SHA-256), salt length = digest length; Ed25519: sign directly
  snapshot   {"type":"orderbook_snapshot","sid","seq","msg":{market_ticker,clock,yes_dollars_fp,no_dollars_fp}}
  delta      {"type":"orderbook_delta","sid","seq","msg":{market_ticker,clock,price_dollars,delta_fp,side:"yes"|"no",ts_ms}}
  `seq` is contiguous per subscription (sid) across snapshots and deltas. A NO-side bid at price p is a
  YES ask at 10000-p pips.
Not testable here: no API key, so the live socket was never exercised.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..core import NS, PIPS_PER_DOLLAR, count_to_centi, dollars_to_pips
from .kalshi_norm import normalize_book, normalize_trade

WS_URL = "wss://external-api-ws.kalshi.com/trade-api/ws/v2"
WS_PATH = "/trade-api/ws/v2"
ENV_KEY_ID = "KALSHI_API_KEY_ID"
ENV_KEY_PATH = "KALSHI_PRIVATE_KEY_PATH"


# ------------------------------------------------------------------ auth
def credentials_from_env(env=None) -> tuple[str, str] | None:
    env = os.environ if env is None else env
    kid, kp = env.get(ENV_KEY_ID), env.get(ENV_KEY_PATH)
    return (kid, kp) if kid and kp else None


def load_private_key(path: str):
    from cryptography.hazmat.primitives import serialization

    with open(path, "rb") as f:
        return serialization.load_pem_private_key(f.read(), password=None)


def sign_text(private_key, text: str) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ed25519, padding

    msg = text.encode("utf-8")
    if isinstance(private_key, ed25519.Ed25519PrivateKey):
        sig = private_key.sign(msg)
    else:
        sig = private_key.sign(msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
                               hashes.SHA256())
    return base64.b64encode(sig).decode("ascii")


def sign_headers(key_id: str, private_key, method: str = "GET", path: str = WS_PATH, ts_ms: int | None = None) -> dict:
    ts = str(int(time.time() * 1000) if ts_ms is None else int(ts_ms))
    return {"KALSHI-ACCESS-KEY": key_id, "KALSHI-ACCESS-TIMESTAMP": ts,
            "KALSHI-ACCESS-SIGNATURE": sign_text(private_key, ts + method + path.split("?")[0])}


# ------------------------------------------------------------------ message conversion
@dataclass
class WsState:
    """Per-connection sequencing state. Reset on every reconnect."""
    last_seq: dict = field(default_factory=dict)   # sid -> last seq seen
    need_snapshot: set = field(default_factory=set)  # tickers whose book is invalid until a snapshot arrives
    resync_requested: bool = False


def _ts_ns(msg: dict, inner: dict) -> int | None:
    ms = inner.get("ts_ms") if inner.get("ts_ms") is not None else msg.get("sending_ts_ms")
    return int(ms) * 1_000_000 if ms is not None else None


def ws_message_to_records(msg: dict, primary_ticker: str | None = None, state: WsState | None = None) -> list[tuple[str, dict, int | None]]:
    """Convert one decoded WS message to [(stream, payload, src_ts_ns)].

    primary_ticker: when given, messages for other markets are ignored (None keeps every market).
    state: when given, `seq` contiguity per sid is checked; a hole yields a `gap` record, drops the delta,
    and marks the ticker as needing a snapshot (state.resync_requested). A snapshot clears that mark.
    """
    typ = msg.get("type")
    if typ not in ("orderbook_snapshot", "orderbook_delta", "trade"):
        return []
    inner = msg.get("msg") or {}
    ticker = inner.get("market_ticker")
    if ticker is None or (primary_ticker is not None and ticker != primary_ticker):
        return []
    out: list[tuple[str, dict, int | None]] = []
    seq, sid = msg.get("seq"), msg.get("sid")
    if state is not None and typ != "trade" and seq is not None:
        last = state.last_seq.get(sid)
        state.last_seq[sid] = seq
        if last is not None and seq != last + 1:
            out.append(("gap", {"ticker": ticker, "reason": f"ws_seq_gap {last}->{seq}"}, None))
            state.need_snapshot.add(ticker)
            state.resync_requested = True
    ts = _ts_ns(msg, inner)
    if typ == "orderbook_snapshot":
        payload = normalize_book(inner, ticker)
        payload["seq"] = seq
        if state is not None:
            state.need_snapshot.discard(ticker)
        out.append(("book", payload, ts))
    elif typ == "orderbook_delta":
        if state is not None and ticker in state.need_snapshot:
            return out  # book invalid until the next snapshot; the gap record above already says so
        p = dollars_to_pips(inner["price_dollars"])
        d = count_to_centi(inner["delta_fp"])
        side = inner["side"]
        if side == "yes":
            side_c, price = "yes_bid", p
        elif side == "no":
            side_c, price = "yes_ask", PIPS_PER_DOLLAR - p
        else:
            raise ValueError(f"unknown delta side {side!r}")
        out.append(("book", {"ticker": ticker, "kind": "delta", "seq": seq, "side": side_c, "price": price, "delta": d}, ts))
    else:  # trade
        out.append(("trade", normalize_trade({**inner, "ticker": ticker}), ts))
    return out


# ------------------------------------------------------------------ async runner
def subscribe_command(tickers: list[str], cmd_id: int = 1) -> dict:
    return {"id": cmd_id, "cmd": "subscribe", "params": {"channels": ["orderbook_delta"], "market_tickers": list(tickers)}}


def get_snapshot_command(sid: int, tickers: list[str], cmd_id: int) -> dict:
    return {"id": cmd_id, "cmd": "update_subscription", "params": {"sids": [sid], "market_tickers": list(tickers), "action": "get_snapshot"}}


async def run_ws(tickers: list[str], on_records: Callable[[list[tuple[str, dict, int | None]]], None], key_id: str,
                 private_key, url: str = WS_URL, stop: asyncio.Event | None = None, max_backoff: float = 60.0,
                 connect: Callable[..., Any] | None = None, log: Callable[[str], None] | None = None) -> None:
    """Subscribe to orderbook_delta for `tickers` and feed canonical records to `on_records`.

    Every (re)connect first emits a `gap` per ticker (reason "ws_reconnect"); the server then sends fresh
    snapshots. On a seq hole a `get_snapshot` is requested for all tickers. Handshake headers are signed
    afresh for each connection. `connect` is injectable for tests (defaults to websockets.connect).
    """
    if connect is None:
        import websockets

        connect = websockets.connect
    log = log or (lambda m: print(m, file=sys.stderr, flush=True))
    stop = stop or asyncio.Event()
    backoff = 1.0
    first = True
    while not stop.is_set():
        try:
            headers = sign_headers(key_id, private_key)
            async with connect(url, additional_headers=headers) as ws:
                backoff = 1.0
                on_records([("gap", {"ticker": t, "reason": "ws_reconnect" if not first else "ws_connect"}, None) for t in tickers])
                first = False
                state = WsState()
                cmd_id = 1
                await ws.send(json.dumps(subscribe_command(tickers, cmd_id)))
                sid: int | None = None
                async for raw in ws:
                    if stop.is_set():
                        return
                    msg = json.loads(raw)
                    if msg.get("type") == "subscribed":
                        sid = (msg.get("msg") or {}).get("sid")
                        continue
                    if msg.get("type") == "error":
                        log(f"ws error message: {(msg.get('msg') or {})}")
                        continue
                    recs = ws_message_to_records(msg, None, state)
                    if recs:
                        on_records(recs)
                    if state.resync_requested and sid is not None:
                        state.resync_requested = False
                        cmd_id += 1
                        await ws.send(json.dumps(get_snapshot_command(sid, tickers, cmd_id)))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log(f"ws connection ended: {type(e).__name__}")  # message omitted: may echo handshake details
        if stop.is_set():
            return
        try:
            await asyncio.wait_for(stop.wait(), timeout=backoff)
        except asyncio.TimeoutError:
            pass
        backoff = min(max_backoff, backoff * 2)
