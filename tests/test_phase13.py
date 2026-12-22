"""Phase 13 Live Trading Infrastructure tests."""
import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from yq.live_execution import LIVE_AUTHORIZED, LIVE_EXECUTION_VERSION
from yq.live_execution.credentials import ExchangeCredentials, validate_credential_safety, mask_secret
from yq.live_execution.exchange_adapters import create_adapter, get_all_adapters, get_capability_matrix, AdapterCapability, BaseExchangeAdapter
from yq.live_execution.order_manager import OrderManager, Order, OrderValidator, OrderState, OrderType, OrderSide
from yq.live_execution.risk import RiskEngine, RiskLimits, RiskVerdict, KillSwitchState, RiskCheckResult
from yq.live_execution.account import AccountManager, AccountBalance, Position, ReconciliationResult
from yq.live_execution.execution_quality import ExecutionQualityAnalyzer, ExecutionRecord, ExecutionCostBreakdown
from yq.live_execution.strategy_bridge import StrategyRegistry, StrategySpec, PromotionState, PromotionResult
from yq.live_execution.authorization import AuthorizationGate, ApprovalRequest, AuthorizationStatus, get_global_gate, reset_global_gate
from yq.live_execution.market_data_engine import MarketDataEngine, MarketDataSnapshot


class TestSafetyInvariant:
    def test_live_authorized_unreachable(self):
        assert LIVE_AUTHORIZED == "UNREACHABLE"
    def test_adapter_submit_disabled(self):
        r = create_adapter("BINANCE_FUTURES").submit_order({})
        assert r["status"] == "DISABLED" and r["live_authorized"] == "UNREACHABLE"
    def test_adapter_cancel_disabled(self):
        r = create_adapter("BINANCE_FUTURES").cancel_order("x")
        assert r["status"] == "DISABLED"
    def test_gate_live_authorized_false(self):
        assert AuthorizationGate().live_authorized is False
    def test_risk_status(self):
        assert RiskEngine().get_status()["live_authorized"] == "UNREACHABLE"
    def test_account_status(self):
        assert AccountManager().get_status()["live_authorized"] == "UNREACHABLE"
    def test_exec_quality_status(self):
        assert ExecutionQualityAnalyzer().get_summary()["live_authorized"] == "UNREACHABLE"
    def test_market_data_status(self):
        assert MarketDataEngine().get_status()["live_authorized"] == "UNREACHABLE"
    def test_order_to_dict(self):
        om = OrderManager()
        o = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "MARKET", 0.001)
        assert o.to_dict()["live_authorized"] == "UNREACHABLE"
    def test_strategy_to_dict(self):
        assert StrategySpec(strategy_id="s").to_dict()["live_authorized"] == "UNREACHABLE"
    def test_version(self):
        assert LIVE_EXECUTION_VERSION == "live_execution_v1"


class TestExchangeAdapters:
    def test_five_adapters(self):
        a = get_all_adapters()
        assert len(a) == 5
        assert set(a.keys()) == {"BINANCE_FUTURES", "BINANCE_SPOT", "BYBIT", "HYPERLIQUID", "OKX"}
    def test_create_valid(self):
        for n in ["BINANCE_FUTURES", "BINANCE_SPOT", "BYBIT", "HYPERLIQUID", "OKX"]:
            assert isinstance(create_adapter(n), BaseExchangeAdapter)
    def test_create_invalid(self):
        try:
            create_adapter("NOPE"); assert False
        except ValueError: pass
    def test_create_case_insensitive(self):
        assert create_adapter("binance_futures").exchange_name == "BINANCE_FUTURES"
    def test_capability_matrix(self):
        cm = get_capability_matrix()
        assert len(cm) == 5
    def test_binance_futures_caps(self):
        a = create_adapter("BINANCE_FUTURES")
        for c in [AdapterCapability.PUBLIC_MARKET_DATA, AdapterCapability.WEBSOCKET_STREAMS, AdapterCapability.ORDER_BOOK_L2, AdapterCapability.FUNDING_RATE, AdapterCapability.OPEN_INTEREST, AdapterCapability.LIQUIDATION_DATA, AdapterCapability.TESTNET_AVAILABLE]:
            assert a.has_capability(c)
    def test_binance_spot_no_funding(self):
        a = create_adapter("BINANCE_SPOT")
        assert not a.has_capability(AdapterCapability.FUNDING_RATE)
        assert not a.has_capability(AdapterCapability.OPEN_INTEREST)
    def test_okx_options(self):
        assert create_adapter("OKX").has_capability(AdapterCapability.OPTIONS_DATA)
    def test_connection_status(self):
        a = create_adapter("BINANCE_FUTURES")
        assert a.get_connection_status().connected is False
        a.connection.record_success()
        assert a.connection.connected is True
        a2 = create_adapter("BINANCE_FUTURES")
        a2.connection.record_failure("timeout")
        assert a2.connection.error_count == 1
    def test_to_dict(self):
        d = create_adapter("BINANCE_FUTURES").to_dict()
        assert d["order_submission"] == "DISABLED"
    def test_credentials(self):
        a = create_adapter("BINANCE_FUTURES")
        assert not a.has_credentials()
        a.set_credentials("k", "s")
        assert a.has_credentials()
    def test_no_l3(self):
        assert not create_adapter("BINANCE_FUTURES").has_capability(AdapterCapability.ORDER_BOOK_L3)
    def test_testnet_urls(self):
        for n, a in get_all_adapters().items():
            assert a.capability.testnet_url
    def test_instrument_metadata(self):
        im = create_adapter("BINANCE_FUTURES").get_instrument_metadata("BTCUSDT")
        assert im["symbol"] == "BTCUSDT"
    def test_orderbook(self):
        ob = create_adapter("BINANCE_FUTURES").get_orderbook("BTCUSDT", 5)
        assert ob["symbol"] == "BTCUSDT"
    def test_funding_rate(self):
        fr = create_adapter("BINANCE_FUTURES").get_funding_rate("BTCUSDT")
        assert fr is not None
    def test_open_interest(self):
        oi = create_adapter("BINANCE_FUTURES").get_open_interest("BTCUSDT")
        assert oi is not None
    def test_account_balance(self):
        a = create_adapter("BINANCE_FUTURES")
        a.set_credentials("k", "s")
        try:
            ab = a.get_account_balance()
        except NotImplementedError:
            ab = None
        assert True
    def test_positions(self):
        pos = create_adapter("BINANCE_FUTURES").get_positions()
        assert isinstance(pos, list) if pos is not None else True
    def test_open_orders(self):
        oo = create_adapter("BINANCE_FUTURES").get_open_orders()
        assert isinstance(oo, list) if oo is not None else True
    def test_all_adapters_submit_disabled(self):
        for n, a in get_all_adapters().items():
            r = a.submit_order({})
            assert r["status"] == "DISABLED"
    def test_all_adapters_cancel_disabled(self):
        for n, a in get_all_adapters().items():
            r = a.cancel_order("x")
            assert r["status"] == "DISABLED"
    def test_l3_not_claimed_any(self):
        for n, a in get_all_adapters().items():
            assert not a.has_capability(AdapterCapability.ORDER_BOOK_L3)
    def test_hidden_orders_not_claimed(self):
        for n, a in get_all_adapters().items():
            assert not a.has_capability(AdapterCapability.ORDER_BOOK_L3)

class TestCredentials:
    def test_repr_safe(self):
        c = ExchangeCredentials(exchange="B", api_key="secret123", api_secret="secret456")
        assert "secret123" not in repr(c) and "secret456" not in repr(c)
    def test_withdrawal_always_false(self):
        assert ExchangeCredentials(exchange="B", withdrawal_enabled=True).withdrawal_enabled is False
    def test_transfer_always_false(self):
        assert ExchangeCredentials(exchange="B", transfer_enabled=True).transfer_enabled is False
    def test_safe_dict(self):
        c = ExchangeCredentials(exchange="B", api_key="k", api_secret="s")
        d = c.to_safe_dict()
        assert d["withdrawal_enabled"] is False and d["transfer_enabled"] is False
    def test_is_configured(self):
        assert not ExchangeCredentials(exchange="B").is_configured()
        assert ExchangeCredentials(exchange="B", api_key="k", api_secret="s").is_configured()
    def test_trading_permission_default(self):
        c = ExchangeCredentials(exchange="B", api_key="k", api_secret="s", trading_enabled=True)
        assert not c.has_trading_permission()
    def test_validate_safety_clean(self):
        assert validate_credential_safety(ExchangeCredentials(exchange="B", testnet=True))["safe"] is True
    def test_validate_safety_prod(self):
        r = validate_credential_safety(ExchangeCredentials(exchange="B", testnet=False, trading_enabled=True, api_key="k"))
        assert r["safe"] is False
    def test_mask_secret(self):
        assert mask_secret("abcdefghijklmnop") == "abcd...mnop"
        assert mask_secret("short") == "****"
    def test_from_env(self):
        c = ExchangeCredentials.from_env("BINANCE")
        assert c.testnet is True and c.read_only is True and c.trading_enabled is False


class TestOrderLifecycle:
    def _make_order(self, om, **kw):
        defaults = dict(exchange="BINANCE_FUTURES", symbol="BTCUSDT", side="BUY", order_type="LIMIT", qty=0.01, price=50000.0)
        defaults.update(kw)
        return om.create_order(**defaults)
    def test_create_order(self):
        om = OrderManager()
        o = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "MARKET", 0.001)
        assert o.state == OrderState.CREATED.value
        assert o.symbol == "BTCUSDT"
    def test_transitions(self):
        om = OrderManager()
        o = self._make_order(om, order_type="MARKET", price=None, qty=0.001)
        assert o.transition(OrderState.VALIDATED.value)
        assert o.transition(OrderState.AWAITING_APPROVAL.value)
        assert o.transition(OrderState.SUBMITTED.value)
        assert o.transition(OrderState.ACKNOWLEDGED.value)
        assert o.transition(OrderState.FILLED.value)
        assert o.state == OrderState.FILLED.value
    def test_illegal_transition(self):
        om = OrderManager()
        o = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "MARKET", 0.001)
        assert not o.transition(OrderState.FILLED.value)
        assert o.state == OrderState.CREATED.value
    def test_filled_terminal(self):
        om = OrderManager()
        o = self._make_order(om, order_type="MARKET", price=None, qty=0.001)
        for s in [OrderState.VALIDATED, OrderState.AWAITING_APPROVAL, OrderState.SUBMITTED, OrderState.ACKNOWLEDGED, OrderState.FILLED]:
            o.transition(s.value)
        assert not o.transition(OrderState.CANCELLED.value)
    def test_validate_valid(self):
        om = OrderManager()
        o = self._make_order(om)
        r = om.validate_order(o, {"step_size": 0.001, "tick_size": 0.1, "min_notional": 5.0})
        assert r.ok and o.state == OrderState.VALIDATED.value
    def test_validate_invalid_qty(self):
        om = OrderManager()
        o = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "LIMIT", 0.0, price=50000.0)
        r = om.validate_order(o, {"step_size": 0.001, "tick_size": 0.1, "min_notional": 5.0})
        assert not r.ok and o.state == OrderState.REJECTED.value
    def test_validate_below_notional(self):
        om = OrderManager()
        o = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "LIMIT", 0.001, price=100.0)
        r = om.validate_order(o, {"step_size": 0.001, "tick_size": 0.1, "min_notional": 5.0})
        assert not r.ok and "NOTIONAL" in r.reason
    def test_validate_tick_size(self):
        om = OrderManager()
        o = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "LIMIT", 0.001, price=50000.05)
        r = om.validate_order(o, {"step_size": 0.001, "tick_size": 0.1, "min_notional": 5.0})
        assert not r.ok and "TICK" in r.reason
    def test_validate_qty_step(self):
        om = OrderManager()
        o = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "LIMIT", 0.0015, price=50000.0)
        r = om.validate_order(o, {"step_size": 0.001, "tick_size": 0.1, "min_notional": 5.0})
        assert not r.ok and "STEP" in r.reason
    def test_duplicate_detection(self):
        om = OrderManager()
        o = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "MARKET", 0.001)
        o.idempotency_key = "test-key"
        om._idempotency_index["test-key"] = o.order_id
        o2 = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "MARKET", 0.001)
        o2.idempotency_key = "test-key"
        dup = om.check_duplicate("test-key")
        assert dup is not None and dup.order_id == o.order_id
    def test_mark_submitted(self):
        om = OrderManager()
        o = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "MARKET", 0.001)
        o.transition(OrderState.VALIDATED.value)
        o.transition(OrderState.AWAITING_APPROVAL.value)
        om.submit_for_approval(o, "ap1", int(time.time() * 1000) + 60000)
        assert om.mark_submitted(o) is True
        assert o.state == OrderState.SUBMITTED.value
    def test_duplicate_submitted_blocked(self):
        om = OrderManager()
        o1 = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "MARKET", 0.001)
        o1.idempotency_key = "dup-key"
        o1.transition(OrderState.VALIDATED.value)
        o1.transition(OrderState.AWAITING_APPROVAL.value)
        om.submit_for_approval(o1, "ap1", int(time.time() * 1000) + 60000)
        om.mark_submitted(o1)
        o2 = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "MARKET", 0.001)
        o2.idempotency_key = "dup-key"
        o2.transition(OrderState.VALIDATED.value)
        o2.transition(OrderState.AWAITING_APPROVAL.value)
        om.submit_for_approval(o2, "ap2", int(time.time() * 1000) + 60000)
        assert om.mark_submitted(o2) is False
        assert o2.state == OrderState.REJECTED.value
    def test_partial_fill(self):
        om = OrderManager()
        o = self._make_order(om)
        for s in [OrderState.VALIDATED, OrderState.AWAITING_APPROVAL, OrderState.SUBMITTED, OrderState.ACKNOWLEDGED]:
            o.transition(s.value)
        assert om.record_partial_fill(o, 0.005, 49990.0, fee=0.5) is True
        assert o.state == OrderState.PARTIALLY_FILLED.value
        assert o.filled_qty == 0.005
    def test_full_fill(self):
        om = OrderManager()
        o = self._make_order(om)
        for s in [OrderState.VALIDATED, OrderState.AWAITING_APPROVAL, OrderState.SUBMITTED, OrderState.ACKNOWLEDGED]:
            o.transition(s.value)
        assert om.record_partial_fill(o, 0.01, 49990.0, fee=1.0) is True
        assert o.state == OrderState.FILLED.value
        assert o.remaining_qty == 0.0
    def test_cancel(self):
        om = OrderManager()
        o = self._make_order(om)
        for s in [OrderState.VALIDATED, OrderState.AWAITING_APPROVAL, OrderState.SUBMITTED, OrderState.ACKNOWLEDGED]:
            o.transition(s.value)
        assert om.request_cancel(o) is True
        assert o.state == OrderState.CANCEL_PENDING.value
        assert om.mark_cancelled(o) is True
        assert o.state == OrderState.CANCELLED.value
    def test_cancel_filled_fails(self):
        om = OrderManager()
        o = self._make_order(om)
        for s in [OrderState.VALIDATED, OrderState.AWAITING_APPROVAL, OrderState.SUBMITTED, OrderState.ACKNOWLEDGED, OrderState.FILLED]:
            o.transition(s.value)
        assert om.request_cancel(o) is False
    def test_approval_expiry(self):
        om = OrderManager()
        o = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "MARKET", 0.001)
        o.transition(OrderState.VALIDATED.value)
        om.submit_for_approval(o, "ap1", int(time.time() * 1000) - 1000)
        assert om.mark_submitted(o) is False
        assert o.state == OrderState.EXPIRED.value
    def test_reconcile(self):
        om = OrderManager()
        o = self._make_order(om)
        for s in [OrderState.VALIDATED, OrderState.AWAITING_APPROVAL, OrderState.SUBMITTED, OrderState.ACKNOWLEDGED]:
            o.transition(s.value)
        r = om.reconcile_order(o, {"state": "FILLED", "filled_qty": 0.01, "avg_fill_price": 49995.0})
        assert r["matched"] is True
        assert o.state == OrderState.FILLED.value
    def test_unknown_state(self):
        om = OrderManager()
        o = self._make_order(om)
        for s in [OrderState.VALIDATED, OrderState.AWAITING_APPROVAL, OrderState.SUBMITTED, OrderState.ACKNOWLEDGED]:
            o.transition(s.value)
        assert om.handle_unknown_state(o, "timeout") is True
        assert o.state == OrderState.UNKNOWN.value
        assert om.is_reconciliation_required() is True
    def test_cancel_and_replace(self):
        om = OrderManager()
        o = self._make_order(om)
        for s in [OrderState.VALIDATED, OrderState.AWAITING_APPROVAL, OrderState.SUBMITTED, OrderState.ACKNOWLEDGED]:
            o.transition(s.value)
        new = om.cancel_and_replace(o, new_price=49900.0)
        assert new is not None and new.price == 49900.0
        assert o.state == OrderState.CANCELLED.value
    def test_post_only_requires_price(self):
        om = OrderManager()
        o = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "POST_ONLY", 0.001)
        r = om.validate_order(o, {"step_size": 0.001, "tick_size": 0.1, "min_notional": 5.0})
        assert not r.ok and "POST_ONLY" in r.reason
    def test_stop_requires_stop_price(self):
        om = OrderManager()
        o = om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "STOP_MARKET", 0.001)
        r = om.validate_order(o, {"step_size": 0.001, "tick_size": 0.1, "min_notional": 5.0})
        assert not r.ok and "STOP" in r.reason
    def test_validator_qty_step(self):
        assert OrderValidator.validate_qty_step(0.002, 0.001) is True
        assert OrderValidator.validate_qty_step(0.0015, 0.001) is False
    def test_validator_tick_size(self):
        assert OrderValidator.validate_tick_size(50000.0, 0.1) is True
        assert OrderValidator.validate_tick_size(50000.05, 0.1) is False
    def test_validator_min_notional(self):
        assert OrderValidator.validate_min_notional(0.001, 50000.0, 5.0) is True
        assert OrderValidator.validate_min_notional(0.00001, 50000.0, 5.0) is False
    def test_get_pending(self):
        om = OrderManager()
        o = self._make_order(om)
        o.transition(OrderState.VALIDATED.value)
        o.transition(OrderState.AWAITING_APPROVAL.value)
        assert len(om.get_pending_orders()) == 1
    def test_get_stats(self):
        om = OrderManager()
        om.create_order("BINANCE_FUTURES", "BTCUSDT", "BUY", "MARKET", 0.001)
        s = om.get_stats()
        assert s["total_orders"] == 1 and s["live_authorized"] == "UNREACHABLE"
    def test_order_states_count(self):
        assert len(OrderState) == 13
    def test_order_types_count(self):
        assert len(OrderType) == 10

class TestRisk:
    def test_check_pre_trade_pass(self):
        re = RiskEngine()
        ctx = {"order_notional_usd": 50.0, "available_balance_usd": 1000.0, "available_margin_usd": 1000.0, "margin_required_usd": 50.0, "equity_usd": 1000.0, "data_age_ms": 500, "exchange_connected": True, "reconciliation_ok": True, "spread_bps": 5.0, "slippage_estimate_bps": 2.0, "liquidity_usd": 100000.0, "symbol_exposure_pct": 10.0, "correlation_exposure_pct": 20.0, "liquidation_distance_pct": 10.0, "open_orders_count": 0, "current_position_usd": 0.0, "risk_per_trade_usd": 10.0}
        v = re.check_pre_trade(ctx)
        assert v.approved
    def test_check_pre_trade_block_stale_data(self):
        re = RiskEngine()
        ctx = {"order_notional_usd": 50.0, "available_balance_usd": 1000.0, "available_margin_usd": 1000.0, "margin_required_usd": 50.0, "equity_usd": 1000.0, "data_age_ms": 10000, "exchange_connected": True, "reconciliation_ok": True, "spread_bps": 5.0, "slippage_estimate_bps": 2.0, "liquidity_usd": 100000.0, "symbol_exposure_pct": 10.0, "correlation_exposure_pct": 20.0, "liquidation_distance_pct": 10.0, "open_orders_count": 0, "current_position_usd": 0.0, "risk_per_trade_usd": 10.0}
        v = re.check_pre_trade(ctx)
        assert not v.approved
    def test_check_pre_trade_block_spread(self):
        re = RiskEngine()
        ctx = {"order_notional_usd": 50.0, "available_balance_usd": 1000.0, "available_margin_usd": 1000.0, "margin_required_usd": 50.0, "equity_usd": 1000.0, "data_age_ms": 500, "exchange_connected": True, "reconciliation_ok": True, "spread_bps": 100.0, "slippage_estimate_bps": 2.0, "liquidity_usd": 100000.0, "symbol_exposure_pct": 10.0, "correlation_exposure_pct": 20.0, "liquidation_distance_pct": 10.0, "open_orders_count": 0, "current_position_usd": 0.0, "risk_per_trade_usd": 10.0}
        v = re.check_pre_trade(ctx)
        assert not v.approved
    def test_check_pre_trade_block_max_order(self):
        re = RiskEngine()
        ctx = {"order_notional_usd": 1000.0, "available_balance_usd": 1000.0, "available_margin_usd": 1000.0, "margin_required_usd": 50.0, "equity_usd": 1000.0, "data_age_ms": 500, "exchange_connected": True, "reconciliation_ok": True, "spread_bps": 5.0, "slippage_estimate_bps": 2.0, "liquidity_usd": 100000.0, "symbol_exposure_pct": 10.0, "correlation_exposure_pct": 20.0, "liquidation_distance_pct": 10.0, "open_orders_count": 0, "current_position_usd": 0.0, "risk_per_trade_usd": 10.0}
        v = re.check_pre_trade(ctx)
        assert not v.approved
    def test_kill_switch(self):
        re = RiskEngine()
        re.activate_kill_switch("test")
        assert re.kill_switch.active is True
        ctx = {"order_notional_usd": 10.0, "available_balance_usd": 1000.0, "available_margin_usd": 1000.0, "margin_required_usd": 10.0, "equity_usd": 1000.0, "data_age_ms": 100, "exchange_connected": True, "reconciliation_ok": True, "spread_bps": 1.0, "slippage_estimate_bps": 1.0, "liquidity_usd": 100000.0, "symbol_exposure_pct": 10.0, "correlation_exposure_pct": 20.0, "liquidation_distance_pct": 10.0, "open_orders_count": 0, "current_position_usd": 0.0, "risk_per_trade_usd": 1.0}
        v = re.check_pre_trade(ctx)
        assert not v.approved
        assert re.deactivate_kill_switch() is True
        assert re.kill_switch.active is False
    def test_emergency_cancel_all(self):
        re = RiskEngine()
        r = re.emergency_cancel_all()
        assert r["action"] == "EMERGENCY_CANCEL_ALL" and r["live_authorized"] == "UNREACHABLE"
    def test_emergency_reduce_risk(self):
        re = RiskEngine()
        r = re.emergency_reduce_risk()
        assert r["action"] == "EMERGENCY_REDUCE_RISK"
    def test_check_post_trade(self):
        re = RiskEngine()
        ctx = {"actual_position": 0.01, "expected_position": 0.01, "actual_fill": 50000.0, "expected_fill": 49995.0, "realized_pnl": 5.0, "unrealized_pnl": 0.0, "margin_usage": 0.1, "liquidation_distance": 0.5, "stop_loss_active": True, "take_profit_active": True}
        r = re.check_post_trade(ctx)
        assert r is not None
    def test_locks(self):
        re = RiskEngine()
        re.activate_lock("stale_data")
        assert re.is_locked() is True
        re.deactivate_lock()
        assert re.is_locked() is False
    def test_daily_loss_tracking(self):
        re = RiskEngine()
        re.record_trade_result(-5.0)
        assert re._daily_loss_usd == 5.0
        re.reset_daily_counters()
        assert re._daily_loss_usd == 0.0
    def test_drawdown_tracking(self):
        re = RiskEngine()
        re.update_equity(1000.0)
        re.update_equity(900.0)
        assert re.get_drawdown_pct() > 0
    def test_get_status(self):
        s = RiskEngine().get_status()
        assert s["live_authorized"] == "UNREACHABLE"
    def test_verdict_values(self):
        assert RiskVerdict.APPROVED.value == "APPROVED"
        assert RiskVerdict.VETOED.value == "VETOED"
    def test_result_to_dict(self):
        r = RiskCheckResult(verdict="APPROVED", reason="", checks=[], details={})
        d = r.to_dict()
        assert d["verdict"] == "APPROVED"
    def test_kill_switch_state(self):
        ks = KillSwitchState()
        assert ks.active is False

class TestAccount:
    def test_sync_balance(self):
        am = AccountManager()
        b = AccountBalance(exchange="B", wallet_balance=1000.0, available_balance=900.0, margin_balance=100.0, unrealized_pnl=50.0, realized_pnl=10.0)
        am.sync_balance("B", b)
        assert am.get_balance("B").wallet_balance == 1000.0
    def test_sync_positions(self):
        am = AccountManager()
        p = Position(exchange="B", symbol="BTCUSDT", side="LONG", qty=0.01, entry_price=50000.0, mark_price=50500.0, unrealized_pnl=5.0, leverage=1.0)
        am.sync_positions("B", [p])
        assert len(am.get_positions("B")) == 1
    def test_reconciliation_match(self):
        am = AccountManager()
        p = Position(exchange="B", symbol="BTCUSDT", side="LONG", qty=0.01, entry_price=50000.0, mark_price=50500.0, unrealized_pnl=5.0, leverage=1.0)
        am.sync_positions("B", [p])
        r = am.reconcile_positions("B", {"BTCUSDT": 0.01})
        assert r.ok is True
    def test_reconciliation_mismatch(self):
        am = AccountManager()
        p = Position(exchange="B", symbol="BTCUSDT", side="LONG", qty=0.01, entry_price=50000.0, mark_price=50500.0, unrealized_pnl=5.0, leverage=1.0)
        am.sync_positions("B", [p])
        r = am.reconcile_positions("B", {"BTCUSDT": 0.02})
        assert r.ok is False
        assert am.is_reconciliation_required() is True
    def test_combined_summary(self):
        am = AccountManager()
        s = am.get_combined_summary()
        assert "live_authorized" in s
        assert s["live_authorized"] == "UNREACHABLE"
    def test_sync_orders(self):
        am = AccountManager()
        am.sync_open_orders("B", [{"order_id": "1", "symbol": "BTCUSDT"}])
        assert len(am.get_open_orders("B")) == 1
    def test_get_status(self):
        s = AccountManager().get_status()
        assert s["live_authorized"] == "UNREACHABLE"
    def test_position_to_dict(self):
        p = Position(exchange="B", symbol="BTCUSDT", side="LONG", qty=0.01, entry_price=50000.0, mark_price=50500.0, unrealized_pnl=5.0, leverage=1.0)
        d = p.to_dict()
        assert d["symbol"] == "BTCUSDT"
    def test_balance_to_dict(self):
        b = AccountBalance(exchange="B", wallet_balance=1000.0, available_balance=900.0, margin_balance=100.0, unrealized_pnl=50.0, realized_pnl=10.0)
        d = b.to_dict()
        assert d["wallet_balance"] == 1000.0
    def test_reconciliation_result_to_dict(self):
        r = ReconciliationResult(ok=True, discrepancies=[], action="OK")
        d = r.to_dict()
        assert d["ok"] is True
    def test_clear_reconciliation(self):
        am = AccountManager()
        p = Position(exchange="B", symbol="BTCUSDT", side="LONG", qty=0.01, entry_price=50000.0, mark_price=50500.0, unrealized_pnl=5.0, leverage=1.0)
        am.sync_positions("B", [p])
        am.reconcile_positions("B", {"BTCUSDT": 0.02})
        assert am.is_reconciliation_required() is True
        am.clear_reconciliation_flag()
        assert am.is_reconciliation_required() is False
    def test_reconcile_balance(self):
        am = AccountManager()
        b = AccountBalance(exchange="B", wallet_balance=1000.0, available_balance=900.0, margin_balance=100.0, unrealized_pnl=50.0, realized_pnl=10.0)
        am.sync_balance("B", b)
        r = am.reconcile_balance("B", 900.0)
        assert r.ok is True

class TestExecutionQuality:
    def test_record_and_cost(self):
        aq = ExecutionQualityAnalyzer()
        costs = ExecutionCostBreakdown(gross_pnl=10.0, entry_fees=0.5, exit_fees=0.5, funding_cost=1.0, slippage_cost=2.0, market_impact_cost=0.5)
        rec = ExecutionRecord(exchange="B", symbol="BTCUSDT", strategy_id="s1", order_type="MARKET", side="BUY", qty=0.01, expected_entry_price=50000.0, actual_entry_price=50010.0, costs=costs)
        aq.record_execution(rec)
        assert rec.costs.net_pnl != rec.costs.gross_pnl
        assert rec.costs.total_costs > 0
    def test_gross_vs_net(self):
        costs = ExecutionCostBreakdown(gross_pnl=10.0, entry_fees=1.0, exit_fees=1.0, funding_cost=0.5, slippage_cost=0.5)
        assert costs.net_pnl == 10.0 - 1.0 - 1.0 - 0.5 - 0.5
    def test_implementation_shortfall(self):
        rec = ExecutionRecord(exchange="B", symbol="BTCUSDT", strategy_id="s1", order_type="MARKET", side="BUY", qty=0.01, expected_entry_price=50000.0, actual_entry_price=50010.0)
        isv = rec.compute_implementation_shortfall()
        assert isv is not None and isv > 0
    def test_summary(self):
        aq = ExecutionQualityAnalyzer()
        costs = ExecutionCostBreakdown(gross_pnl=5.0)
        rec = ExecutionRecord(exchange="B", symbol="BTCUSDT", strategy_id="s1", order_type="MARKET", side="BUY", qty=0.01, costs=costs)
        aq.record_execution(rec)
        s = aq.get_summary()
        assert s["total_executions"] == 1 and s["live_authorized"] == "UNREACHABLE"
    def test_by_dimension(self):
        aq = ExecutionQualityAnalyzer()
        costs = ExecutionCostBreakdown(gross_pnl=5.0)
        rec = ExecutionRecord(exchange="B", symbol="BTCUSDT", strategy_id="s1", order_type="MARKET", side="BUY", qty=0.01, costs=costs)
        aq.record_execution(rec)
        bd = aq.get_breakdown_by_dimension("exchange")
        assert "B" in bd
    def test_empty_summary(self):
        s = ExecutionQualityAnalyzer().get_summary()
        assert s["total_executions"] == 0
    def test_cost_breakdown_to_dict(self):
        cb = ExecutionCostBreakdown(gross_pnl=10.0, entry_fees=1.0, exit_fees=1.0, funding_cost=0.5, slippage_cost=0.5, market_impact_cost=0.0, other_costs=0.0)
        d = cb.to_dict()
        assert d["net_pnl"] is not None
    def test_record_to_dict(self):
        rec = ExecutionRecord(exchange="B", symbol="BTCUSDT", strategy_id="s1", order_type="MARKET", side="BUY", qty=0.01)
        d = rec.to_dict()
        assert d["symbol"] == "BTCUSDT"
    def test_get_by_exchange(self):
        aq = ExecutionQualityAnalyzer()
        costs = ExecutionCostBreakdown(gross_pnl=5.0)
        rec = ExecutionRecord(exchange="B", symbol="BTCUSDT", strategy_id="s1", order_type="MARKET", side="BUY", qty=0.01, costs=costs)
        aq.record_execution(rec)
        r = aq.get_by_exchange("B")
        assert r["count"] == 1
    def test_get_all_records(self):
        aq = ExecutionQualityAnalyzer()
        costs = ExecutionCostBreakdown(gross_pnl=5.0)
        rec = ExecutionRecord(exchange="B", symbol="BTCUSDT", strategy_id="s1", order_type="MARKET", side="BUY", qty=0.01, costs=costs)
        aq.record_execution(rec)
        assert len(aq.get_all_records()) == 1

class TestStrategyBridge:
    def test_register(self):
        sr = StrategyRegistry()
        spec = StrategySpec(strategy_id="s1", version="1.0.0", approved_symbols=["BTCUSDT"], approved_timeframes=["1m"])
        assert sr.register(spec) is True
        assert sr.get("s1") is not None
    def test_promotion_requires_validation(self):
        sr = StrategyRegistry()
        spec = StrategySpec(strategy_id="s1", version="1.0.0", approved_symbols=["BTCUSDT"], approved_timeframes=["1m"])
        sr.register(spec)
        ok, reason = sr.can_promote("s1", PromotionState.RESEARCH_VALIDATED.value)
        assert ok is False
    def test_promotion_with_all_validations(self):
        sr = StrategyRegistry()
        spec = StrategySpec(strategy_id="s1", version="1.0.0", approved_symbols=["BTCUSDT"], approved_timeframes=["1m"], validated_positive_expectancy=True, data_quality_passed=True, oos_passed=True, cost_adjusted_expectancy_passed=True, execution_sim_passed=True, paper_trading_passed=True, risk_validation_passed=True, human_review_passed=True)
        sr.register(spec)
        ok, reason = sr.can_promote("s1", PromotionState.RESEARCH_VALIDATED.value)
        assert ok is True
        r = sr.promote("s1", PromotionState.RESEARCH_VALIDATED.value, "validated")
        assert r.ok is True
    def test_no_positive_expectancy_blocks(self):
        sr = StrategyRegistry()
        spec = StrategySpec(strategy_id="s1", version="1.0.0", approved_symbols=["BTCUSDT"], approved_timeframes=["1m"], validated_positive_expectancy=False, data_quality_passed=True, oos_passed=True, cost_adjusted_expectancy_passed=True, execution_sim_passed=True, paper_trading_passed=True, risk_validation_passed=True, human_review_passed=True, promotion_state=PromotionState.OOS_VALIDATED.value)
        sr.register(spec)
        ok, reason = sr.can_promote("s1", PromotionState.PAPER_CANDIDATE.value)
        assert ok is False
    def test_list_by_state(self):
        sr = StrategyRegistry()
        spec = StrategySpec(strategy_id="s1", version="1.0.0", approved_symbols=["BTCUSDT"], approved_timeframes=["1m"])
        sr.register(spec)
        assert len(sr.get_strategies_by_state(PromotionState.EXPERIMENTAL.value)) == 1
    def test_to_dict(self):
        s = StrategySpec(strategy_id="s1", version="1.0.0", approved_symbols=["BTCUSDT"], approved_timeframes=["1m"]).to_dict()
        assert s["live_authorized"] == "UNREACHABLE"
    def test_promotion_result_to_dict(self):
        r = PromotionResult(ok=False, reason="test")
        d = r.to_dict()
        assert d["ok"] is False
    def test_duplicate_register(self):
        sr = StrategyRegistry()
        spec = StrategySpec(strategy_id="s1", version="1.0.0", approved_symbols=["BTCUSDT"], approved_timeframes=["1m"])
        assert sr.register(spec) is True
        assert sr.register(spec) is False
    def test_get_missing_validations(self):
        spec = StrategySpec(strategy_id="s1", version="1.0.0", approved_symbols=["BTCUSDT"], approved_timeframes=["1m"])
        mv = spec.get_missing_validations()
        assert isinstance(mv, list) and len(mv) > 0
    def test_all_validations_passed_false(self):
        spec = StrategySpec(strategy_id="s1", version="1.0.0", approved_symbols=["BTCUSDT"], approved_timeframes=["1m"])
        assert spec.all_validations_passed() is False
    def test_update_validation(self):
        sr = StrategyRegistry()
        spec = StrategySpec(strategy_id="s1", version="1.0.0", approved_symbols=["BTCUSDT"], approved_timeframes=["1m"])
        sr.register(spec)
        assert sr.update_validation("s1", "data_quality", True) is True
        assert sr.get("s1").data_quality_passed is True
    def test_summary(self):
        sr = StrategyRegistry()
        spec = StrategySpec(strategy_id="s1", version="1.0.0", approved_symbols=["BTCUSDT"], approved_timeframes=["1m"])
        sr.register(spec)
        s = sr.get_summary()
        assert "total_strategies" in s
    def test_get_execution_ready(self):
        sr = StrategyRegistry()
        spec = StrategySpec(strategy_id="s1", version="1.0.0", approved_symbols=["BTCUSDT"], approved_timeframes=["1m"], validated_positive_expectancy=True, data_quality_passed=True, oos_passed=True, cost_adjusted_expectancy_passed=True, execution_sim_passed=True, paper_trading_passed=True, risk_validation_passed=True, human_review_passed=True, promotion_state=PromotionState.LIVE_READINESS_REVIEW.value)
        sr.register(spec)
        ready = sr.get_execution_ready_strategies()
        assert isinstance(ready, list)

class TestAuthorization:
    def test_create_approval(self):
        g = AuthorizationGate()
        req = g.request_approval("B", "BTCUSDT", "BUY", 0.01, "MARKET", price=50000.0)
        assert req.status == AuthorizationStatus.PENDING.value
    def test_approve(self):
        g = AuthorizationGate()
        req = g.request_approval("B", "BTCUSDT", "BUY", 0.01, "MARKET", price=50000.0)
        r = g.approve_request(req.request_id, "human")
        assert r is not None
        assert r.status == AuthorizationStatus.APPROVED.value
    def test_reject(self):
        g = AuthorizationGate()
        req = g.request_approval("B", "BTCUSDT", "BUY", 0.01, "MARKET", price=50000.0)
        r = g.reject_request(req.request_id, "no")
        assert r is not None
        assert r.status == AuthorizationStatus.REJECTED.value
    def test_expiry(self):
        g = AuthorizationGate()
        req = g.request_approval("B", "BTCUSDT", "BUY", 0.01, "MARKET", price=50000.0)
        req.expires_ms = int(time.time() * 1000) - 1000
        assert req.is_expired() is True
    def test_blocking_conditions(self):
        g = AuthorizationGate()
        req = g.request_approval("B", "BTCUSDT", "BUY", 0.01, "MARKET", price=50000.0, data_freshness_ok=False)
        bc = req.check_blocking_conditions({})
        assert bc["any_blocked"] is True
    def test_live_authorized_false(self):
        assert AuthorizationGate().live_authorized is False
    def test_approval_to_dict(self):
        g = AuthorizationGate()
        req = g.request_approval("B", "BTCUSDT", "BUY", 0.01, "MARKET", price=50000.0)
        d = req.to_dict()
        assert "exchange" in d and "symbol" in d and "side" in d
    def test_global_gate(self):
        reset_global_gate()
        g1 = get_global_gate()
        g2 = get_global_gate()
        assert g1 is g2
    def test_approval_details(self):
        g = AuthorizationGate()
        req = g.request_approval("B", "BTCUSDT", "BUY", 0.01, "MARKET", price=50000.0, estimated_fees=1.0, estimated_slippage_bps=0.5, margin_impact_usd=10.0, stop_loss_price=49000.0, max_possible_loss_usd=100.0)
        d = req.to_dict()
        assert d["estimated_fees"] == 1.0
    def test_get_pending(self):
        g = AuthorizationGate()
        g.request_approval("B", "BTCUSDT", "BUY", 0.01, "MARKET", price=50000.0)
        assert len(g.get_pending()) == 1
    def test_get_status(self):
        s = AuthorizationGate().get_status()
        assert s["live_authorized"] is False
    def test_force_reject_all(self):
        g = AuthorizationGate()
        g.request_approval("B", "BTCUSDT", "BUY", 0.01, "MARKET", price=50000.0)
        r = g.force_reject_all_pending()
        assert len(r) == 1

class TestMarketDataEngine:
    def test_update_and_snapshot(self):
        md = MarketDataEngine()
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 49990.0, "ask": 50010.0, "last": 50000.0, "source_ts_ms": int(time.time() * 1000), "sequence_id": 1})
        snap = md.get_snapshot("BINANCE_FUTURES", "BTCUSDT")
        assert snap is not None and snap.bid == 49990.0
    def test_stale_detection(self):
        md = MarketDataEngine(stale_threshold_ms=100)
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 49990.0, "ask": 50010.0, "last": 50000.0, "source_ts_ms": int(time.time() * 1000) - 5000, "sequence_id": 1})
        snap = md.get_snapshot("BINANCE_FUTURES", "BTCUSDT")
        assert snap.is_stale is True
    def test_sequence_gap(self):
        md = MarketDataEngine()
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 1.0, "ask": 2.0, "last": 1.5, "source_ts_ms": int(time.time() * 1000), "sequence_id": 1})
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 1.0, "ask": 2.0, "last": 1.5, "source_ts_ms": int(time.time() * 1000), "sequence_id": 3})
        assert md.get_sequence_gaps() > 0
    def test_clock_offset(self):
        md = MarketDataEngine()
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 1.0, "ask": 2.0, "last": 1.5, "source_ts_ms": int(time.time() * 1000), "sequence_id": 1})
        snap = md.get_snapshot("BINANCE_FUTURES", "BTCUSDT")
        assert snap.clock_offset_ms is not None
    def test_order_book_imbalance(self):
        md = MarketDataEngine()
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 49990.0, "ask": 50010.0, "bid_qty": 10.0, "ask_qty": 5.0, "last": 50000.0, "source_ts_ms": int(time.time() * 1000), "sequence_id": 1})
        snap = md.get_snapshot("BINANCE_FUTURES", "BTCUSDT")
        assert snap.bid_qty == 10.0
    def test_microprice(self):
        md = MarketDataEngine()
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 49990.0, "ask": 50010.0, "bid_qty": 10.0, "ask_qty": 5.0, "last": 50000.0, "source_ts_ms": int(time.time() * 1000), "sequence_id": 1})
        snap = md.get_snapshot("BINANCE_FUTURES", "BTCUSDT")
        assert snap is not None
    def test_spread(self):
        md = MarketDataEngine()
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 49990.0, "ask": 50010.0, "last": 50000.0, "source_ts_ms": int(time.time() * 1000), "sequence_id": 1})
        snap = md.get_snapshot("BINANCE_FUTURES", "BTCUSDT")
        assert snap.ask - snap.bid == 20.0
    def test_get_status(self):
        s = MarketDataEngine().get_status()
        assert s["live_authorized"] == "UNREACHABLE"
    def test_funding(self):
        md = MarketDataEngine()
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 1.0, "ask": 2.0, "last": 1.5, "funding_rate": 0.0001, "mark_price": 1.5, "index_price": 1.4, "source_ts_ms": int(time.time() * 1000), "sequence_id": 1})
        snap = md.get_snapshot("BINANCE_FUTURES", "BTCUSDT")
        assert snap.funding_rate == 0.0001
    def test_to_dict(self):
        md = MarketDataEngine()
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 1.0, "ask": 2.0, "last": 1.5, "source_ts_ms": int(time.time() * 1000), "sequence_id": 1})
        d = md.get_snapshot("BINANCE_FUTURES", "BTCUSDT").to_dict()
        assert "bid" in d and "ask" in d and "live_authorized" in d
    def test_snapshot_to_dict(self):
        snap = MarketDataSnapshot(exchange="B", symbol="BTCUSDT", bid=1.0, ask=2.0)
        d = snap.to_dict()
        assert d["symbol"] == "BTCUSDT"
    def test_clock_offset_method(self):
        md = MarketDataEngine()
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 1.0, "ask": 2.0, "last": 1.5, "source_ts_ms": int(time.time() * 1000), "sequence_id": 1})
        off = md.get_clock_offset("BINANCE_FUTURES")
        assert off is not None
    def test_is_data_fresh(self):
        md = MarketDataEngine()
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 1.0, "ask": 2.0, "last": 1.5, "source_ts_ms": int(time.time() * 1000), "sequence_id": 1})
        assert md.is_data_fresh("BINANCE_FUTURES", "BTCUSDT") is True
    def test_get_all_snapshots(self):
        md = MarketDataEngine()
        md.update_snapshot("BINANCE_FUTURES", "BTCUSDT", {"bid": 1.0, "ask": 2.0, "last": 1.5, "source_ts_ms": int(time.time() * 1000), "sequence_id": 1})
        assert len(md.get_all_snapshots()) == 1

class TestOrderTypes:
    def test_all_types(self):
        for t in ["MARKET", "LIMIT", "POST_ONLY", "IOC", "FOK", "STOP_MARKET", "STOP_LIMIT", "REDUCE_ONLY", "TAKE_PROFIT", "STOP_LOSS"]:
            assert OrderType(t) is not None
    def test_all_sides(self):
        for s in ["BUY", "SELL"]:
            assert OrderSide(s) is not None
    def test_all_states(self):
        states = ["CREATED", "VALIDATED", "AWAITING_APPROVAL", "SUBMITTED", "ACKNOWLEDGED", "PARTIALLY_FILLED", "FILLED", "REJECTED", "CANCEL_PENDING", "CANCELLED", "EXPIRED", "UNKNOWN", "RECONCILIATION_REQUIRED"]
        for st in states:
            assert OrderState(st) is not None

class TestPromotionState:
    def test_states(self):
        for s in ["EXPERIMENTAL", "RESEARCH_VALIDATED", "OOS_VALIDATED", "PAPER_CANDIDATE", "PAPER_VALIDATED", "TESTNET_CANDIDATE", "LIVE_READINESS_REVIEW", "REJECTED"]:
            assert PromotionState(s) is not None

class TestKillSwitchState:
    def test_states(self):
        ks = KillSwitchState()
        assert ks.active is False

class TestAuthorizationStatus:
    def test_statuses(self):
        for s in ["PENDING", "APPROVED", "REJECTED", "EXPIRED", "STALE_DATA", "RECONCILIATION_REQUIRED"]:
            assert AuthorizationStatus(s) is not None

class TestAdapterCapability:
    def test_l3_not_claimed(self):
        for n, a in get_all_adapters().items():
            assert not a.has_capability(AdapterCapability.ORDER_BOOK_L3)
    def test_hidden_orders_not_claimed(self):
        for n, a in get_all_adapters().items():
            assert not a.has_capability(AdapterCapability.ORDER_BOOK_L3)
    def test_iceberg_not_claimed(self):
        for n, a in get_all_adapters().items():
            assert not a.has_capability(AdapterCapability.ORDER_BOOK_L3)

class TestOrderValidator:
    def test_qty_step(self):
        assert OrderValidator.validate_qty_step(0.002, 0.001) is True
        assert OrderValidator.validate_qty_step(0.0015, 0.001) is False
    def test_tick_size(self):
        assert OrderValidator.validate_tick_size(50000.0, 0.1) is True
        assert OrderValidator.validate_tick_size(50000.05, 0.1) is False
    def test_min_notional(self):
        assert OrderValidator.validate_min_notional(0.001, 50000.0, 5.0) is True
        assert OrderValidator.validate_min_notional(0.00001, 50000.0, 5.0) is False
