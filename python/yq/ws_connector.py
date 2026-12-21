"""Async WebSocket connector for Binance USD-M Futures public market streams.

Official rules verified on 2026-12-21 (docs/PHASE2_DATA_SOURCE_RESEARCH.md):
  - Base: wss://fstream.binance.com with routed paths:
      /public  high-frequency public data (depth, bookTicker)
      /market  regular market data (aggTrade, markPrice)
  - Combined stream URL: <base>/stream?streams=<stream>/<stream>
    Wrapper: {"stream": "<name>", "data": <payload>}
  - Symbols in stream names are lowercase.
  - A connection is valid for 24 hours; the server pings every 3 minutes and
    expects pong within 10 minutes (websockets library answers pings automatically).
  - Max 1024 streams per connection; limit of 10 incoming messages per second
    (that limit applies to messages sent TO Binance, e.g. SUBSCRIBE requests).

This connector is independent of strategy/risk code. It emits normalized
events and raw records through callbacks and never places orders.
"""
from __future__ import annotations

import asyncio
import json
import random
import time
from collections import deque
from typing import Any, Callable

from .core import log, make_event, now_ms
from .orderbook import parse_levels
from .tradeflow import interpret_aggressor

CONNECTION_STATES = ("CONNECTING", "CONNECTED", "RECONNECTING", "DISCONNECTED", "STOPPED")
# A socket that is open but silent is not healthy. `DEGRADED` is therefore a
# *health verdict* (see per-connection `health`), not a socket state: the socket
# is still CONNECTED, but the feed is behind. This avoids fake state transitions.
CONNECTION_HEALTH = ("HEALTHY", "DEGRADED", "UNHEALTHY", "UNKNOWN")
MAX_RAW_CHARS = 65536


class MalformedMessage(ValueError):
    """Raised when a WS message cannot be validated or normalized."""


def _req_int(data: dict, key: str) -> int:
    v = data.get(key)
    if isinstance(v, bool) or v is None:
        raise MalformedMessage(f"missing integer field {key}")
    try:
        return int(v)
    except (TypeError, ValueError):
        raise MalformedMessage(f"bad integer field {key}")


def _opt_int(data: dict, key: str) -> int | None:
    v = data.get(key)
    if v is None:
        return None
    if isinstance(v, bool):
        raise MalformedMessage(f"bad integer field {key}")
    try:
        return int(v)
    except (TypeError, ValueError):
        raise MalformedMessage(f"bad integer field {key}")


def _req_float(data: dict, key: str) -> float:
    v = data.get(key)
    if isinstance(v, bool) or v is None:
        raise MalformedMessage(f"missing number field {key}")
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise MalformedMessage(f"bad number field {key}")
    if x != x or x in (float("inf"), float("-inf")):
        raise MalformedMessage(f"non-finite number field {key}")
    return x


def _opt_float(data: dict, key: str) -> float | None:
    v = data.get(key)
    if v is None:
        return None
    return _req_float(data, key)


def _req_symbol(data: dict) -> str:
    s = data.get("s")
    if not isinstance(s, str) or not s.strip():
        raise MalformedMessage("missing symbol field s")
    s = s.strip().upper()
    if not all(ch.isalnum() for ch in s):
        raise MalformedMessage("bad symbol field s")
    return s


def stream_base_urls(stream_cfg: dict) -> dict[str, str]:
    return {
        "public": str(stream_cfg.get("base_url_public") or "wss://fstream.binance.com/public").rstrip("/"),
        "market": str(stream_cfg.get("base_url_market") or "wss://fstream.binance.com/market").rstrip("/"),
    }


def build_stream_plan(stream_cfg: dict) -> dict[str, dict]:
    """Build routed combined-stream URLs. One connection per routed endpoint
    (public + market), not one connection per field or per stream."""
    symbols = [str(s).upper() for s in (stream_cfg.get("symbols") or [])]
    max_symbols = int(stream_cfg.get("max_symbols", 6) or 6)
    symbols = symbols[: max(0, max_symbols)]
    depth_stream = str(stream_cfg.get("depth_stream") or "depth@100ms")
    trade_stream = str(stream_cfg.get("trade_stream") or "aggTrade")
    mark_stream = str(stream_cfg.get("mark_price_stream") or "markPrice@1s")
    bbo_stream = str(stream_cfg.get("book_ticker_stream") or "bookTicker")
    # Phase 3 subscription options: bookTicker is optional (it was ~94% of live
    # messages in Phase 2). Empty/"none"/"off" or explicit false disables it.
    def _enabled(flag_key: str, name: str) -> bool:
        if stream_cfg.get(flag_key) is False:
            return False
        return name.strip().lower() not in ("", "none", "off", "false", "disabled")
    use_bbo = _enabled("book_ticker_enabled", bbo_stream)
    use_mark = _enabled("mark_price_enabled", mark_stream)
    bases = stream_base_urls(stream_cfg)
    public_streams: list[str] = []
    market_streams: list[str] = []
    for sym in symbols:
        low = sym.lower()
        public_streams.append(f"{low}@{depth_stream}")
        if use_bbo:
            public_streams.append(f"{low}@{bbo_stream}")
        market_streams.append(f"{low}@{trade_stream}")
        if use_mark:
            market_streams.append(f"{low}@{mark_stream}")
    plan: dict[str, dict] = {}
    if public_streams:
        plan["public"] = {
            "url": f"{bases['public']}/stream?streams=" + "/".join(public_streams),
            "streams": public_streams,
        }
    if market_streams:
        plan["market"] = {
            "url": f"{bases['market']}/stream?streams=" + "/".join(market_streams),
            "streams": market_streams,
        }
    return {"symbols": symbols, "connections": plan, "max_symbols": max_symbols,
            "book_ticker_enabled": use_bbo, "mark_price_enabled": use_mark}


def normalize_ws_message(stream_name: str, data: dict, receive_ts_ms: int, *,
                         venue: str = "BINANCE", market_type: str = "PERP_USDT",
                         source: str = "ws_native", receive_mono_ns: int | None = None) -> dict:
    """Validate and normalize one Binance USD-M WS payload into the project envelope.

    Raises MalformedMessage for unknown event types, missing/invalid fields.
    Aggregated trade (aggTrade) payload:
      e, E, s, a (agg trade id), p, q, f, l, T, m (buyer is maker), st
    Depth diff payload:
      e=depthUpdate, E, T, s, U, u, pu, b, a, ps, st
    Mark price payload:
      e=markPriceUpdate, E, s, p, i, P, r, ap, T, st
    Book ticker payload:
      e=bookTicker, u, E, T, s, b, B, a, A, ps, st
    """
    if not isinstance(data, dict):
        raise MalformedMessage("payload is not an object")
    etype = data.get("e")
    if not isinstance(etype, str):
        raise MalformedMessage("missing event type e")
    symbol = _req_symbol(data)
    event_ts = _req_int(data, "E")

    if etype == "depthUpdate":
        first_id = _req_int(data, "U")
        last_id = _req_int(data, "u")
        prev_id = _opt_int(data, "pu")
        if last_id < first_id:
            raise MalformedMessage("u < U")
        try:
            bids = [[str(p), str(q)] for p, q in parse_levels(data.get("b") or [])]
            asks = [[str(p), str(q)] for p, q in parse_levels(data.get("a") or [])]
        except ValueError as exc:
            raise MalformedMessage(f"bad depth levels: {exc}")
        if not bids and not asks:
            raise MalformedMessage("depthUpdate without levels")
        payload = {
            "first_update_id": first_id, "last_update_id": last_id,
            "prev_update_id": prev_id, "bids": bids, "asks": asks,
            "event_ts_ms": event_ts,
            "transaction_ts_ms": _opt_int(data, "T"),
        }
        return make_event(
            "BOOK_DELTA", venue, market_type, symbol, payload,
            stream=stream_name or f"{symbol.lower()}@depth", source=source,
            exchange_ts_ms=event_ts, sequence_id=last_id, prev_sequence_id=prev_id,
            receive_ts_ms=receive_ts_ms, receive_mono_ns=receive_mono_ns,
        )

    if etype == "aggTrade":
        agg_id = _req_int(data, "a")
        px = _req_float(data, "p")
        qty = _req_float(data, "q")
        if px <= 0 or qty <= 0:
            raise MalformedMessage("trade price/qty must be positive")
        m = data.get("m")
        if not isinstance(m, bool):
            raise MalformedMessage("aggTrade missing boolean m (buyer maker flag)")
        aggressor = interpret_aggressor(m)
        payload = {
            "trade_id": agg_id, "agg_trade_id": agg_id,
            "first_trade_id": _opt_int(data, "f"), "last_trade_id": _opt_int(data, "l"),
            "px": px, "qty": qty, "quote_qty": px * qty,
            "aggressor": aggressor, "aggressor_source": "exchange_flag",
            "buyer_maker": m, "transaction_ts_ms": _opt_int(data, "T"),
            "event_ts_ms": event_ts,
        }
        return make_event(
            "TRADE", venue, market_type, symbol, payload,
            stream=stream_name or f"{symbol.lower()}@aggTrade", source=source,
            exchange_ts_ms=event_ts, sequence_id=agg_id, receive_ts_ms=receive_ts_ms,
            receive_mono_ns=receive_mono_ns,
        )

    if etype == "markPriceUpdate":
        payload = {
            "mark_px": _req_float(data, "p"), "index_px": _req_float(data, "i"),
            "estimated_settle_px": _opt_float(data, "P"),
            "funding_rate": _req_float(data, "r"),
            "mark_avg_px": _opt_float(data, "ap"),
            "next_funding_ts_ms": _opt_int(data, "T"),
            "event_ts_ms": event_ts,
        }
        return make_event(
            "MARK_PRICE", venue, market_type, symbol, payload,
            stream=stream_name or f"{symbol.lower()}@markPrice", source=source,
            exchange_ts_ms=event_ts, sequence_id=None, receive_ts_ms=receive_ts_ms,
            receive_mono_ns=receive_mono_ns,
        )

    if etype == "bookTicker":
        payload = {
            "bid_px": _req_float(data, "b"), "bid_qty": _req_float(data, "B"),
            "ask_px": _req_float(data, "a"), "ask_qty": _req_float(data, "A"),
            "update_id": _opt_int(data, "u"),
            "transaction_ts_ms": _opt_int(data, "T"),
        }
        if payload["bid_px"] <= 0 or payload["ask_px"] <= 0 or payload["bid_px"] >= payload["ask_px"]:
            raise MalformedMessage("bookTicker crossed or non-positive quote")
        if payload["bid_qty"] < 0 or payload["ask_qty"] < 0:
            raise MalformedMessage("bookTicker negative quantity")
        return make_event(
            "BBO", venue, market_type, symbol, payload,
            stream=stream_name or f"{symbol.lower()}@bookTicker", source=source,
            exchange_ts_ms=event_ts, sequence_id=payload["update_id"], receive_ts_ms=receive_ts_ms,
            receive_mono_ns=receive_mono_ns,
        )

    raise MalformedMessage(f"unsupported event type {etype!r}")


def parse_ws_frame(raw_text: str | bytes) -> tuple[str | None, dict]:
    """Parse a raw combined/raw frame. Returns (stream_name, payload dict)."""
    if isinstance(raw_text, bytes):
        try:
            raw_text = raw_text.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise MalformedMessage(f"invalid utf-8: {exc}")
    try:
        obj = json.loads(raw_text)
    except (TypeError, ValueError) as exc:
        raise MalformedMessage(f"invalid JSON: {exc}")
    if not isinstance(obj, dict):
        raise MalformedMessage("frame is not a JSON object")
    if "stream" in obj and "data" in obj:
        stream = obj.get("stream")
        data = obj.get("data")
        if not isinstance(stream, str) or not isinstance(data, dict):
            raise MalformedMessage("bad combined stream wrapper")
        return stream, data
    if "result" in obj and "id" in obj and "e" not in obj:
        # SUBSCRIBE/UNSUBSCRIBE acknowledgement (no event)
        return None, {"__ack__": True}
    if "code" in obj and "msg" in obj and "e" not in obj:
        raise MalformedMessage(f"exchange error frame: {obj.get('code')} {obj.get('msg')}")
    return None, obj


class BinanceFuturesWSConnector:
    """Two multiplexed public WS connections (public route + market route)."""

    def __init__(self, cfg: dict, *, on_event: Callable[[dict], Any] | None = None,
                 on_raw: Callable[[dict], Any] | None = None,
                 on_state: Callable[[dict], Any] | None = None,
                 on_error: Callable[[str, Any], Any] | None = None,
                 connect_factory: Callable[..., Any] | None = None,
                 clock: Callable[[], int] | None = None,
                 clock_monotonic: Callable[[], float] | None = None,
                 clock_monotonic_ns: Callable[[], int] | None = None,
                 rng: random.Random | None = None) -> None:
        stream_cfg = dict(cfg.get("stream", cfg) if isinstance(cfg, dict) else {})
        self.stream_cfg = stream_cfg
        self.venue = str(stream_cfg.get("venue") or "BINANCE")
        self.market_type = str(stream_cfg.get("market_type") or "PERP_USDT")
        self.plan = build_stream_plan(stream_cfg)
        self.symbols: list[str] = self.plan["symbols"]
        self._symbol_set = set(self.symbols)
        self._on_event = on_event
        self._on_raw = on_raw
        self._on_state = on_state
        self._on_error = on_error
        self._connect_factory = connect_factory
        self._clock = clock or now_ms
        self._mono = clock_monotonic or time.monotonic
        self._mono_ns = clock_monotonic_ns or time.monotonic_ns
        self._rng = rng or random.Random()
        rc = stream_cfg.get("reconnect") or {}
        self.backoff_base_s = max(0.01, float(rc.get("base_ms", 500)) / 1000.0)
        self.backoff_max_s = max(self.backoff_base_s, float(rc.get("max_ms", 30000)) / 1000.0)
        self.jitter = max(0.0, float(rc.get("jitter", 0.25)))
        self.max_connection_s = max(5.0, float(stream_cfg.get("max_connection_seconds", 82800)))
        self.recv_timeout_s = max(1.0, float(stream_cfg.get("recv_timeout_sec", 30.0)))
        # Phase 5: explicit retry policy (0 = unlimited), health window and lifecycle log.
        self.max_retries = max(0, int(rc.get("max_retries", 0)))
        self.degraded_after_ms = max(1000, int(stream_cfg.get("degraded_after_ms", 15000)))
        self.retries_exhausted = 0
        self._lifecycle: deque[dict] = deque(maxlen=200)
        self._downtime_total_ms = 0.0

        self._stop_event: asyncio.Event | None = None
        self._tasks: list[asyncio.Task] = []
        self.state = "STOPPED"
        self._ever_connected = False
        self._conns: dict[str, dict] = {
            name: {"name": name, "state": "STOPPED", "url": info["url"], "stream_count": len(info["streams"]),
                   "connected_at_ms": None, "last_message_ts_ms": None, "messages": 0,
                   "reconnects": 0, "errors": 0, "last_error": None, "attempts": 0,
                   "last_disconnected_at_ms": None, "last_backoff_ms": None,
                   "subscriptions_restored": 0, "last_connect_url": None,
                   "downtime_ms": 0.0, "last_downtime_ms": None, "health": "UNKNOWN",
                   "message_age_ms": None, "retries_exhausted": 0}
            for name, info in self.plan["connections"].items()
        }
        self.messages_received = 0
        self.events_emitted = 0
        self.malformed_messages = 0
        self.acks_received = 0
        self.unknown_symbol_messages = 0
        self.reconnects = 0
        self.connection_errors = 0
        self.callback_errors = 0
        self.last_message_ts_ms: int | None = None
        self.last_event_ts_ms: int | None = None
        self.last_receive_ts_ms: int | None = None

    # ------------------------------------------------------------- callbacks/state
    def _emit_state(self) -> None:
        self._update_overall_state()
        if self._on_state is not None:
            try:
                self._on_state(self.status())
            except Exception:
                self.callback_errors += 1

    def _error(self, kind: str, detail: Any) -> None:
        if self._on_error is not None:
            try:
                self._on_error(kind, detail)
            except Exception:
                self.callback_errors += 1

    def _set_conn(self, name: str, state: str, **extra: Any) -> None:
        c = self._conns[name]
        prev = c["state"]
        c["state"] = state
        c.update(extra)
        if prev != state:
            self._lifecycle.appendleft({"ts_ms": self._clock(), "connection": name,
                                        "from": prev, "to": state,
                                        "reason": extra.get("last_error")})
        self._emit_state()

    def _update_overall_state(self) -> None:
        if self._stop_event is not None and self._stop_event.is_set() and not self._tasks:
            self.state = "STOPPED"
            return
        states = [c["state"] for c in self._conns.values()]
        if not states:
            self.state = "STOPPED"
        elif any(s == "CONNECTED" for s in states):
            self.state = "CONNECTED"
        elif self._ever_connected and any(s in ("DISCONNECTED", "CONNECTING") for s in states):
            self.state = "RECONNECTING"
        elif all(s == "STOPPED" for s in states):
            self.state = "STOPPED"
        elif all(s == "DISCONNECTED" for s in states) and self._ever_connected:
            self.state = "DISCONNECTED"
        else:
            self.state = "CONNECTING"

    def _handle_message(self, connection_name: str, raw_text: str | bytes, receive_ts_ms: int,
                        receive_mono_ns: int | None = None) -> None:
        """Parse one frame. Never raises: malformed frames are counted and reported."""
        rx_mono_ns = int(receive_mono_ns) if receive_mono_ns is not None else int(self._mono_ns())
        self.messages_received += 1
        self.last_message_ts_ms = int(receive_ts_ms)
        conn = self._conns.get(connection_name)
        if conn is not None:
            conn["messages"] += 1
            conn["last_message_ts_ms"] = int(receive_ts_ms)
        raw_str = raw_text.decode("utf-8", "replace") if isinstance(raw_text, bytes) else str(raw_text)
        raw_capped = raw_str[:MAX_RAW_CHARS]
        try:
            stream_name, data = parse_ws_frame(raw_str)
            if data.get("__ack__"):
                self.acks_received += 1
                return
            event = normalize_ws_message(
                stream_name or "", data, int(receive_ts_ms),
                venue=self.venue, market_type=self.market_type, source="ws_native",
                receive_mono_ns=rx_mono_ns,
            )
        except MalformedMessage as exc:
            self.malformed_messages += 1
            if conn is not None:
                conn["errors"] += 1
                conn["last_error"] = str(exc)
            self._emit_raw({"receive_ts_ms": int(receive_ts_ms), "stream": connection_name,
                            "symbol": None, "venue": self.venue, "raw_json": raw_capped,
                            "parsed": False, "error": str(exc)[:240]})
            self._error("MALFORMED_MESSAGE", {"connection": connection_name, "error": str(exc)[:240]})
            return
        except Exception as exc:  # defensive: parser bug must not crash the feed
            self.malformed_messages += 1
            self._emit_raw({"receive_ts_ms": int(receive_ts_ms), "stream": connection_name,
                            "symbol": None, "venue": self.venue, "raw_json": raw_capped,
                            "parsed": False, "error": f"parser error: {type(exc).__name__}"})
            self._error("PARSE_ERROR", {"connection": connection_name, "error": str(exc)[:240]})
            return

        sym = event["symbol"]
        if self._symbol_set and sym not in self._symbol_set:
            self.unknown_symbol_messages += 1
            self._emit_raw({"receive_ts_ms": int(receive_ts_ms), "stream": event["stream"],
                            "symbol": sym, "venue": self.venue, "raw_json": raw_capped,
                            "parsed": True, "error": None})
            return
        self._emit_raw({"receive_ts_ms": int(receive_ts_ms), "stream": event["stream"],
                        "symbol": sym, "venue": self.venue, "raw_json": raw_capped,
                        "parsed": True, "error": None})
        self.events_emitted += 1
        self.last_event_ts_ms = int(receive_ts_ms)
        self.last_receive_ts_ms = int(receive_ts_ms)
        if self._on_event is not None:
            try:
                self._on_event(event)
            except Exception as exc:
                self.callback_errors += 1
                self._error("EVENT_CALLBACK_ERROR", str(exc)[:240])

    def _emit_raw(self, record: dict) -> None:
        if self._on_raw is not None:
            try:
                self._on_raw(record)
            except Exception:
                self.callback_errors += 1

    def ingest_raw_frame(self, connection_name: str, raw_text: str | bytes,
                         receive_ts_ms: int | None = None,
                         receive_mono_ns: int | None = None) -> None:
        """Feed one frame manually (used by tests and replay-style injection)."""
        self._handle_message(connection_name, raw_text,
                             receive_ts_ms if receive_ts_ms is not None else self._clock(),
                             receive_mono_ns)

    # ------------------------------------------------------------- connection loop
    def _connect_kwargs(self) -> dict:
        return {
            "ping_interval": None,   # server sends ping every 3 min; websockets replies pong automatically
            "ping_timeout": None,
            "close_timeout": 2,
            "open_timeout": 10,
            "max_size": 4 * 1024 * 1024,
            "max_queue": 512,
            # Happy Eyeballs: on this machine the IPv6 route to fstream.binance.com
            # stalls ~15-20 s, so race IPv4 after 0.25 s (measured handshake ~1 s).
            "happy_eyeballs_delay": 0.25,
            "interleave": 1,
        }

    async def _connection_loop(self, name: str, url: str, first_attempt_state: str = "CONNECTING") -> None:
        backoff = self.backoff_base_s
        attempt = 0
        assert self._stop_event is not None
        while not self._stop_event.is_set():
            was_reconnect = attempt > 0
            prior_connected = self._ever_connected
            state = first_attempt_state if attempt == 0 else "RECONNECTING"
            self._conns[name]["attempts"] = int(self._conns[name].get("attempts", 0)) + 1
            self._set_conn(name, state, last_error=None if attempt == 0 else self._conns[name].get("last_error"),
                           last_connect_url=url)
            if attempt > 0:
                self._conns[name]["reconnects"] += 1
                self.reconnects += 1
            try:
                opener = self._connect_factory(url, **self._connect_kwargs()) if self._connect_factory \
                    else __import__("websockets").connect(url, **self._connect_kwargs())
                async with opener as ws:
                    conn_started = self._mono()
                    attempt = 0
                    if was_reconnect and self._conns[name].get("last_disconnected_at_ms"):
                        down = max(0, self._clock() - int(self._conns[name]["last_disconnected_at_ms"]))
                        self._conns[name]["last_downtime_ms"] = down
                        self._conns[name]["downtime_ms"] = round(
                            float(self._conns[name].get("downtime_ms") or 0.0) + down, 1)
                        self._downtime_total_ms += down
                    self._ever_connected = True
                    extra = {"connected_at_ms": self._clock(), "last_error": None, "last_connect_url": url}
                    if was_reconnect and prior_connected:
                        extra["subscriptions_restored"] = int(self._conns[name].get("subscriptions_restored", 0)) + 1
                    self._set_conn(name, "CONNECTED", **extra)
                    self._emit_state()
                    backoff = self.backoff_base_s
                    last_rx = self._mono()
                    while not self._stop_event.is_set():
                        life_left = self.max_connection_s - (self._mono() - conn_started)
                        if life_left <= 0:
                            self._conns[name]["last_error"] = "PLANNED_RECONNECT_24H"
                            break
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=min(self.recv_timeout_s, life_left))
                        except asyncio.TimeoutError:
                            if self._mono() - last_rx >= self.recv_timeout_s:
                                self._conns[name]["last_error"] = "RECV_TIMEOUT"
                                break
                            continue
                        if raw is None:
                            self._conns[name]["last_error"] = "SOCKET_CLOSED"
                            break
                        last_rx = self._mono()
                        self._handle_message(name, raw, self._clock(), self._mono_ns())
                    self._set_conn(name, "DISCONNECTED", last_disconnected_at_ms=self._clock())
            except asyncio.CancelledError:
                self._set_conn(name, "DISCONNECTED", last_error="CANCELLED", last_disconnected_at_ms=self._clock())
                raise
            except Exception as exc:
                self.connection_errors += 1
                msg = f"{type(exc).__name__}: {exc}"[:240]
                self._conns[name]["errors"] += 1
                self._set_conn(name, "DISCONNECTED", last_error=msg, last_disconnected_at_ms=self._clock())
                self._error("CONNECTION_ERROR", {"connection": name, "error": msg})
            if self._stop_event.is_set():
                break
            attempt += 1
            if self.max_retries and attempt > self.max_retries:
                self.retries_exhausted += 1
                self._conns[name]["retries_exhausted"] += 1
                self._conns[name]["last_error"] = f"MAX_RETRIES_EXCEEDED({self.max_retries})"
                self._set_conn(name, "DISCONNECTED", last_error=self._conns[name]["last_error"])
                self._error("MAX_RETRIES_EXCEEDED", {"connection": name, "retries": self.max_retries})
                break
            # Exponential backoff with jitter, interruptible by stop.
            delay = min(self.backoff_max_s, backoff) * (1.0 + self._rng.uniform(0.0, self.jitter))
            self._conns[name]["last_backoff_ms"] = round(delay * 1000.0, 1)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=max(0.01, delay))
                break
            except asyncio.TimeoutError:
                pass
            backoff = min(self.backoff_max_s, backoff * 2.0)

    async def run(self) -> None:
        """Run all configured connections until stop() is called."""
        self._stop_event = asyncio.Event()
        self._tasks = []
        self.state = "CONNECTING"
        self._emit_state()
        for name, info in self.plan["connections"].items():
            self._tasks.append(asyncio.create_task(self._connection_loop(name, info["url"])))
        try:
            await self._stop_event.wait()
        finally:
            for t in self._tasks:
                t.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks = []
            self.state = "STOPPED"
            for c in self._conns.values():
                c["state"] = "STOPPED"
            self._emit_state()

    def request_stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()

    def _decorate_connection_health(self) -> None:
        """Compute per-connection health; an open but silent socket is DEGRADED."""
        now = self._clock()
        for c in self._conns.values():
            age = (now - int(c["last_message_ts_ms"])) if c.get("last_message_ts_ms") else None
            c["message_age_ms"] = age
            state = c.get("state")
            if state == "CONNECTED":
                if age is None:
                    c["health"] = "DEGRADED"       # connected, no data yet
                elif age > self.degraded_after_ms:
                    c["health"] = "DEGRADED"       # connected but silent
                else:
                    c["health"] = "HEALTHY"
            elif state in ("CONNECTING", "RECONNECTING"):
                c["health"] = "UNKNOWN"
            elif state == "STOPPED":
                c["health"] = "UNKNOWN"
            else:
                c["health"] = "UNHEALTHY"

    def status(self) -> dict:
        self._update_overall_state()
        self._decorate_connection_health()
        return {
            "venue": self.venue,
            "market_type": self.market_type,
            "state": self.state,
            "symbols": list(self.symbols),
            "max_symbols": self.plan["max_symbols"],
            "streams": {name: info["streams"] for name, info in self.plan["connections"].items()},
            "subscriptions": {name: info["streams"] for name, info in self.plan["connections"].items()},
            "subscription_options": {"book_ticker_enabled": self.plan.get("book_ticker_enabled"),
                                    "mark_price_enabled": self.plan.get("mark_price_enabled")},
            "subscription_acks": {"acks_received": self.acks_received,
                                  "mode": "combined-stream URL subscription (no SUBSCRIBE frames sent)"},
            "connections": {name: dict(c) for name, c in self._conns.items()},
            "messages_received": self.messages_received,
            "events_emitted": self.events_emitted,
            "malformed_messages": self.malformed_messages,
            "acks_received": self.acks_received,
            "unknown_symbol_messages": self.unknown_symbol_messages,
            "reconnects": self.reconnects,
            "connection_errors": self.connection_errors,
            "callback_errors": self.callback_errors,
            "retries_exhausted": self.retries_exhausted,
            "max_retries": self.max_retries,
            "downtime_ms": round(self._downtime_total_ms, 1),
            "lifecycle": list(self._lifecycle)[:50],
            "connection_health": ([c["health"] for c in self._conns.values()] or ["UNKNOWN"]),
            "last_message_ts_ms": self.last_message_ts_ms,
            "last_event_ts_ms": self.last_event_ts_ms,
            "source": "ws_native",
            "data_level": "L2_AGGREGATED+DEPTH_AND_AGGTRADE",
        }
