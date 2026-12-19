import asyncio
import base64
import json

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa

from runmon.adapters.kalshi_norm import normalize_book
from runmon.adapters.kalshi_ws import (WS_PATH, WsState, credentials_from_env, load_private_key, run_ws, sign_headers,
                                       ws_message_to_records)

T = "KXNBAGAME-26DEC19PORCHA-CHA"

# shaped from docs.kalshi.com/websockets/orderbook-updates.md examples
SNAP = {"type": "orderbook_snapshot", "sending_ts_ms": 1669149841234, "sid": 2, "seq": 2,
        "msg": {"market_ticker": T, "market_id": "9b0f6b43-5b68-4f9f-9f02-9a2d1b8ac1a1", "clock": 4182057,
                "yes_dollars_fp": [["0.0800", "300.00"], ["0.2200", "333.00"]],
                "no_dollars_fp": [["0.5400", "20.00"], ["0.5600", "146.00"]]}}


def delta(seq, side, price, d, ticker=T):
    return {"type": "orderbook_delta", "sending_ts_ms": 1669149841123, "sid": 2, "seq": seq,
            "msg": {"market_ticker": ticker, "market_id": "x", "clock": 4182061, "price_dollars": price, "delta_fp": d, "side": side,
                    "ts_ms": 1669149841000}}


def test_snapshot_equals_rest_normalisation():
    (stream, payload, ts), = ws_message_to_records(SNAP, T)
    rest = {"orderbook_fp": {"yes_dollars": SNAP["msg"]["yes_dollars_fp"], "no_dollars": SNAP["msg"]["no_dollars_fp"]}}
    want = normalize_book(rest, T)
    assert stream == "book" and ts == 1669149841234 * 10**6
    assert payload.pop("seq") == 2
    assert payload == want
    assert payload["yes_bids"] == [[2200, 33300], [800, 30000]] and payload["yes_asks"] == [[4400, 14600], [4600, 2000]]


def test_empty_snapshot_for_determined_market():
    msg = {"type": "orderbook_snapshot", "sid": 2, "seq": 9, "msg": {"market_ticker": T, "market_id": "", "clock": 0}}
    (_, p, _), = ws_message_to_records(msg, T)
    assert p["yes_bids"] == [] and p["yes_asks"] == []


def test_deltas_both_sides():
    (_, p, ts), = ws_message_to_records(delta(3, "yes", "0.2200", "-54.00"), T)
    assert p == {"ticker": T, "kind": "delta", "seq": 3, "side": "yes_bid", "price": 2200, "delta": -5400}
    assert ts == 1669149841000 * 10**6
    (_, p, _), = ws_message_to_records(delta(4, "no", "0.5600", "10.00"), T)
    assert p == {"ticker": T, "kind": "delta", "seq": 4, "side": "yes_ask", "price": 4400, "delta": 1000}


def test_other_tickers_and_control_messages_ignored():
    assert ws_message_to_records(delta(3, "yes", "0.2200", "1.00", ticker="OTHER"), T) == []
    assert ws_message_to_records({"type": "subscribed", "msg": {"channel": "orderbook_delta", "sid": 2}}, T) == []
    assert len(ws_message_to_records(delta(3, "yes", "0.2200", "1.00", ticker="OTHER"), None)) == 1


def test_trade_message():
    m = {"type": "trade", "sid": 11, "seq": 2, "msg": {"trade_id": "d91b", "market_ticker": T, "yes_price_dollars": "0.3600",
         "no_price_dollars": "0.6400", "count_fp": "136.00", "taker_side": "no", "taker_outcome_side": "no",
         "is_block_trade": False, "ts_ms": 1669149841000}}
    (s, p, ts), = ws_message_to_records(m, T)
    assert s == "trade" and p == {"ticker": T, "yes_price": 3600, "count": 13600, "taker_side": "no", "block": False}


def test_seq_gap_emits_gap_drops_deltas_until_snapshot():
    st = WsState()
    assert [r[0] for r in ws_message_to_records(SNAP, T, st)] == ["book"]
    assert [r[0] for r in ws_message_to_records(delta(3, "yes", "0.2200", "1.00"), T, st)] == ["book"]
    out = ws_message_to_records(delta(5, "yes", "0.2200", "1.00"), T, st)  # seq 4 missing
    assert [r[0] for r in out] == ["gap"] and out[0][1]["ticker"] == T and "3->5" in out[0][1]["reason"]
    assert st.resync_requested
    assert ws_message_to_records(delta(6, "no", "0.5000", "1.00"), T, st) == []  # still invalid
    snap = dict(SNAP, seq=7)
    out = ws_message_to_records(snap, T, st)
    assert [r[0] for r in out] == ["book"] and out[0][1]["seq"] == 7
    assert [r[0] for r in ws_message_to_records(delta(8, "yes", "0.2200", "1.00"), T, st)] == ["book"]


def test_signing_rsa_pss_documented_headers():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    h = sign_headers("key-id-123", key, ts_ms=1700000000123)
    assert set(h) == {"KALSHI-ACCESS-KEY", "KALSHI-ACCESS-TIMESTAMP", "KALSHI-ACCESS-SIGNATURE"}
    assert h["KALSHI-ACCESS-KEY"] == "key-id-123" and h["KALSHI-ACCESS-TIMESTAMP"] == "1700000000123"
    key.public_key().verify(base64.b64decode(h["KALSHI-ACCESS-SIGNATURE"]), b"1700000000123GET" + WS_PATH.encode(),
                            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
    # query strings are never part of the signed path
    h2 = sign_headers("k", key, path="/trade-api/ws/v2?x=1", ts_ms=5)
    key.public_key().verify(base64.b64decode(h2["KALSHI-ACCESS-SIGNATURE"]), b"5GET/trade-api/ws/v2",
                            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())


def test_signing_ed25519_and_pem_loading(tmp_path):
    key = ed25519.Ed25519PrivateKey.generate()
    p = tmp_path / "k.pem"
    p.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    k2 = load_private_key(str(p))
    h = sign_headers("k", k2, ts_ms=42)
    key.public_key().verify(base64.b64decode(h["KALSHI-ACCESS-SIGNATURE"]), b"42GET/trade-api/ws/v2")


def test_credentials_from_env():
    assert credentials_from_env({}) is None
    assert credentials_from_env({"KALSHI_API_KEY_ID": "a"}) is None
    assert credentials_from_env({"KALSHI_API_KEY_ID": "a", "KALSHI_PRIVATE_KEY_PATH": "/p"}) == ("a", "/p")


class FakeWS:
    def __init__(self, msgs):
        self.msgs, self.sent = msgs, []

    async def send(self, s):
        self.sent.append(json.loads(s))

    def __aiter__(self):
        async def gen():
            for m in self.msgs:
                yield json.dumps(m)
        return gen()


def test_run_ws_reconnect_gap_subscribe_and_resnapshot():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    stop = asyncio.Event()
    conns = []
    scripts = [
        [{"type": "subscribed", "msg": {"channel": "orderbook_delta", "sid": 2}}, SNAP, delta(5, "yes", "0.22", "1.00")],
        [{"type": "subscribed", "msg": {"channel": "orderbook_delta", "sid": 3}}, dict(SNAP, sid=3, seq=1)],
    ]
    headers_seen = []

    class Ctx:
        def __init__(self, ws):
            self.ws = ws

        async def __aenter__(self):
            return self.ws

        async def __aexit__(self, *a):
            return False

    def connect(url, additional_headers=None):
        headers_seen.append(additional_headers)
        ws = FakeWS(scripts[len(conns)])
        conns.append(ws)
        if len(conns) == 2:
            asyncio.get_running_loop().call_later(0.05, stop.set)
        return Ctx(ws)

    got = []

    async def main():
        await run_ws([T], got.extend, "kid", key, stop=stop, connect=connect, log=lambda m: None, max_backoff=0.01)

    asyncio.run(main())
    kinds = [(s, p.get("reason") or p.get("kind")) for s, p, _ in got]
    assert kinds[0] == ("gap", "ws_connect")
    assert ("gap", "ws_reconnect") in kinds
    assert any(k[0] == "gap" and str(k[1]).startswith("ws_seq_gap") for k in kinds)
    assert conns[0].sent[0]["cmd"] == "subscribe" and conns[0].sent[0]["params"] == {"channels": ["orderbook_delta"], "market_tickers": [T]}
    assert conns[0].sent[1]["cmd"] == "update_subscription" and conns[0].sent[1]["params"]["action"] == "get_snapshot"
    assert conns[0].sent[1]["params"]["sids"] == [2]
    assert len(headers_seen) == 2 and all(h["KALSHI-ACCESS-KEY"] == "kid" for h in headers_seen)
