"""Phase 11 tests — Autonomous Market Intelligence & Quant Trading Autopilot."""
import sys
import os
import time
import tempfile
import shutil

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import pytest

from yq.market_intelligence import (
    MarketDataSupervisor, SupervisorConfig,
    ExchangeRegistry, ExchangeAdapter, ExchangeConnectivityStatus,
    InstrumentRegistry, Instrument, InstrumentStatus, InstrumentType,
    MarketDataNormalizer, NormalizedEvent, NormalizationStatus,
    DataQualityMonitor, QualityCheckResult,
    DataGapDetector, Gap,
    DataRecovery, RecoveryCheckpoint,
    MarketDataStorage, StoragePartition,
    MarketDataCatalog, CatalogEntry,
    MarketDataReplay, ReplayConfig, ReplayState,
    MarketDataHealth, StreamHealth, HealthAlert, HealthAlertLevel,
    MarketDataReporter, CollectionReport,
    MarketDataScheduler, ScheduledTask, ScheduleType, TaskStatus,
    HistoricalDataCollector, CollectionConfig, CollectionProgress, CollectionStatus,
    WebSocketCollector, WebSocketConfig, WebSocketState,
)
from yq.market_intelligence import DataType, ExchangeName

from yq.microstructure_intelligence import (
    MicrostructureEngine, MicrostructureConfig, FeatureVector,
    FeatureAvailability,
)

from yq.paper_autopilot import (
    PaperPortfolio, PaperOrder, PaperPosition,
    OrderSide, OrderType, OrderStatus,
)

from yq.autopilot import (
    AutopilotSupervisor, AutopilotConfig, AutopilotState,
    OperatingMode, AuditRecord,
)


# ── Market Intelligence Tests ──────────────────────────────────────────────

class TestExchangeRegistry:
    def test_default_registry(self):
        reg = ExchangeRegistry()
        assert len(reg.get_all_adapters()) > 0

    def test_get_adapter(self):
        reg = ExchangeRegistry()
        adapter = reg.get_adapter(ExchangeName.BINANCE)
        assert adapter is not None
        assert adapter.exchange == ExchangeName.BINANCE

    def test_mark_connected(self):
        reg = ExchangeRegistry()
        assert reg.mark_connected(ExchangeName.BINANCE)
        adapter = reg.get_adapter(ExchangeName.BINANCE)
        assert adapter.connectivity_status == ExchangeConnectivityStatus.CONNECTED

    def test_get_summary(self):
        reg = ExchangeRegistry()
        summary = reg.get_summary()
        assert "total_exchanges" in summary
        assert summary["total_exchanges"] > 0

    def test_get_available_exchanges(self):
        reg = ExchangeRegistry()
        exchanges = reg.get_available_exchanges()
        assert ExchangeName.BINANCE in exchanges


class TestInstrumentRegistry:
    def test_default_instruments(self):
        reg = InstrumentRegistry()
        assert len(reg.get_all()) > 0
        assert reg.validate_symbol("BTCUSDT")

    def test_validate_symbol(self):
        reg = InstrumentRegistry()
        assert reg.validate_symbol("BTCUSDT")
        assert not reg.validate_symbol("INVALID")

    def test_get_by_exchange(self):
        reg = InstrumentRegistry()
        instruments = reg.get_by_exchange(ExchangeName.BINANCE)
        assert len(instruments) > 0

    def test_update_price(self):
        reg = InstrumentRegistry()
        assert reg.update_price("BTCUSDT", 50000.0)
        inst = reg.get("BTCUSDT")
        assert inst.last_price == 50000.0

    def test_get_summary(self):
        reg = InstrumentRegistry()
        summary = reg.get_summary()
        assert "total_instruments" in summary
        assert summary["total_instruments"] >= 6

    def test_validate_quantity(self):
        inst = Instrument(symbol="BTCUSDT", min_quantity=0.001, max_quantity=100.0)
        assert inst.validate_quantity(0.01)
        assert not inst.validate_quantity(0.0001)
        assert not inst.validate_quantity(200.0)

    def test_validate_price(self):
        inst = Instrument(symbol="BTCUSDT", tick_size=0.01)
        assert inst.validate_price(100.00)
        assert not inst.validate_price(0)
        assert not inst.validate_price(-1.0)


class TestMarketDataNormalizer:
    def test_normalize_trade(self):
        norm = MarketDataNormalizer()
        raw = {"E": 1700000000000, "p": "50000.0", "q": "1.5", "m": False, "a": 12345}
        event = norm.normalize(raw, ExchangeName.BINANCE, DataType.TRADE, "BTCUSDT")
        assert event.normalization_status == NormalizationStatus.OK
        assert event.data["price"] == 50000.0
        assert event.data["quantity"] == 1.5
        assert event.data["side"] == "BUY"

    def test_normalize_bbo(self):
        norm = MarketDataNormalizer()
        raw = {"E": 1700000000000, "b": "50000.0", "B": "1.0", "a": "50001.0", "A": "1.0", "u": 100}
        event = norm.normalize(raw, ExchangeName.BINANCE, DataType.BBO, "BTCUSDT")
        assert event.data["bid_px"] == 50000.0
        assert event.data["ask_px"] == 50001.0
        assert event.data["mid_px"] == 50000.5

    def test_normalize_mark_price(self):
        norm = MarketDataNormalizer()
        raw = {"E": 1700000000000, "p": "50000.0", "i": "49999.0", "r": "0.0001"}
        event = norm.normalize(raw, ExchangeName.BINANCE, DataType.MARK_PRICE, "BTCUSDT")
        assert event.data["mark_px"] == 50000.0
        assert event.data["index_px"] == 49999.0
        assert event.data["funding_rate"] == 0.0001

    def test_validate_normalized(self):
        norm = MarketDataNormalizer()
        raw = {"E": 1700000000000, "p": "50000.0", "q": "1.5", "m": False}
        event = norm.normalize(raw, ExchangeName.BINANCE, DataType.TRADE, "BTCUSDT")
        assert norm.validate_normalized(event)


class TestDataQualityMonitor:
    def test_record_event(self):
        monitor = DataQualityMonitor()
        results = monitor.record_event("BTCUSDT", DataType.TRADE, 1700000000000, "trade_1")
        assert len(results) > 0

    def test_duplicate_detection(self):
        monitor = DataQualityMonitor()
        monitor.record_event("BTCUSDT", DataType.TRADE, 1700000000000, "trade_1")
        results = monitor.record_event("BTCUSDT", DataType.TRADE, 1700000001000, "trade_1")
        dup = [r for r in results if r.check_name == "duplicate"]
        assert len(dup) > 0
        assert not dup[0].passed

    def test_get_quality_status(self):
        monitor = DataQualityMonitor()
        monitor.record_event("BTCUSDT", DataType.TRADE, int(time.time() * 1000), "t1")
        status = monitor.get_quality_status("BTCUSDT", DataType.TRADE)
        assert status.value in ("HEALTHY", "DEGRADED", "STALE", "MISSING")

    def test_reset(self):
        monitor = DataQualityMonitor()
        monitor.record_event("BTCUSDT", DataType.TRADE, 1700000000000, "t1")
        monitor.reset("BTCUSDT", DataType.TRADE)
        assert "BTCUSDT:TRADE" not in monitor._last_event_ts


class TestDataGapDetector:
    def test_detect_time_gaps(self):
        detector = DataGapDetector(max_gap_ms=1000)
        ts = [1000, 2000, 5000, 6000]
        gaps = detector.detect_time_gaps(ts, "BTCUSDT", DataType.TRADE)
        assert len(gaps) == 1
        assert gaps[0].duration_ms == 3000

    def test_detect_sequence_gaps(self):
        detector = DataGapDetector()
        seqs = [1, 2, 5, 6]
        gaps = detector.detect_sequence_gaps(seqs, "BTCUSDT", DataType.TRADE)
        assert len(gaps) == 1
        assert gaps[0].expected_events == 2

    def test_get_coverage_report(self):
        detector = DataGapDetector()
        ts = [1000, 2000, 3000, 4000]
        report = detector.get_coverage_report(1000, 4000, ts)
        assert "coverage_pct" in report
        assert report["event_count"] == 4

    def test_no_gaps(self):
        detector = DataGapDetector(max_gap_ms=2000)
        ts = [1000, 1500, 2000, 2500]
        gaps = detector.detect_time_gaps(ts, "BTCUSDT", DataType.TRADE)
        assert len(gaps) == 0


class TestMarketDataStorage:
    def setup_method(self):
        self.tmpdir = tempfile.mkdtemp()
        self.storage = MarketDataStorage(base_dir=self.tmpdir)

    def teardown_method(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_create_partition(self):
        partition = self.storage.create_partition("BTCUSDT", DataType.TRADE, "2024-01-01")
        assert partition.symbol == "BTCUSDT"
        assert partition.event_type == DataType.TRADE

    def test_append_and_read(self):
        self.storage.create_partition("BTCUSDT", DataType.TRADE, "2024-01-01")
        event = {"price": 50000.0, "qty": 1.0}
        assert self.storage.append_event("BTCUSDT", DataType.TRADE, "2024-01-01", event)
        events = self.storage.read_events("BTCUSDT", DataType.TRADE, "2024-01-01")
        assert len(events) == 1
        assert events[0]["price"] == 50000.0

    def test_get_storage_summary(self):
        summary = self.storage.get_storage_summary()
        assert "total_partitions" in summary
        assert "total_rows" in summary

    def test_get_partition_path(self):
        path = self.storage.get_partition_path("BTCUSDT", DataType.TRADE, "2024-01-01")
        assert "BTCUSDT" in path
        assert "TRADE" in path


class TestMarketDataCatalog:
    def test_add_and_search(self):
        catalog = MarketDataCatalog()
        entry = CatalogEntry(
            entry_id="e1", symbol="BTCUSDT", exchange=ExchangeName.BINANCE,
            event_type=DataType.TRADE, start_ts=1000, end_ts=2000, row_count=100
        )
        catalog.add_entry(entry)
        results = catalog.search(symbol="BTCUSDT")
        assert len(results) == 1

    def test_get_coverage(self):
        catalog = MarketDataCatalog()
        entry = CatalogEntry(
            entry_id="e1", symbol="BTCUSDT", exchange=ExchangeName.BINANCE,
            event_type=DataType.TRADE, start_ts=1000, end_ts=2000, row_count=100
        )
        catalog.add_entry(entry)
        coverage = catalog.get_coverage("BTCUSDT", DataType.TRADE)
        assert coverage["total_rows"] == 100

    def test_get_summary(self):
        catalog = MarketDataCatalog()
        summary = catalog.get_summary()
        assert "total_entries" in summary

    def test_remove_entry(self):
        catalog = MarketDataCatalog()
        entry = CatalogEntry(
            entry_id="e1", symbol="BTCUSDT", exchange=ExchangeName.BINANCE,
            event_type=DataType.TRADE, start_ts=1000, end_ts=2000
        )
        catalog.add_entry(entry)
        assert catalog.remove_entry("e1")
        assert catalog.get_entry("e1") is None


class TestMarketDataReplay:
    def test_create_session(self):
        replay = MarketDataReplay()
        config = ReplayConfig(symbol="BTCUSDT", event_types=[DataType.TRADE],
                            start_ts=1000, end_ts=2000)
        state = replay.create_session("s1", config)
        assert state is not None
        assert state.config.symbol == "BTCUSDT"

    def test_load_and_replay(self):
        replay = MarketDataReplay()
        config = ReplayConfig(symbol="BTCUSDT", event_types=[DataType.TRADE],
                            start_ts=1000, end_ts=2000)
        replay.create_session("s1", config)
        events = [{"timestamp_ms": 1500, "price": 50000.0}, {"timestamp_ms": 1600, "price": 50100.0}]
        count = replay.load_events("s1", events)
        assert count == 2
        replay.start("s1")
        event = replay.get_next_event("s1")
        assert event is not None
        assert event["price"] == 50000.0

    def test_pause_resume(self):
        replay = MarketDataReplay()
        config = ReplayConfig(symbol="BTCUSDT", event_types=[DataType.TRADE],
                            start_ts=1000, end_ts=2000)
        replay.create_session("s1", config)
        replay.start("s1")
        assert replay.pause("s1")
        assert replay.resume("s1")

    def test_get_progress(self):
        replay = MarketDataReplay()
        config = ReplayConfig(symbol="BTCUSDT", event_types=[DataType.TRADE],
                            start_ts=1000, end_ts=2000)
        replay.create_session("s1", config)
        events = [{"timestamp_ms": 1500}, {"timestamp_ms": 1600}]
        replay.load_events("s1", events)
        replay.start("s1")
        replay.get_next_event("s1")
        progress = replay.get_progress("s1")
        assert progress["events_replayed"] == 1


class TestMarketDataHealth:
    def test_get_or_create_stream(self):
        health = MarketDataHealth()
        stream = health.get_or_create_stream("BTCUSDT", DataType.TRADE)
        assert stream is not None
        assert stream.symbol == "BTCUSDT"

    def test_process_event(self):
        health = MarketDataHealth()
        from yq.market_intelligence.market_data_normalizer import NormalizedEvent
        event = NormalizedEvent(
            event_type=DataType.TRADE, exchange=ExchangeName.BINANCE,
            symbol="BTCUSDT", timestamp_ms=int(time.time() * 1000),
            data={"price": 50000.0}
        )
        alerts = health.process_event(event)
        assert isinstance(alerts, list)

    def test_get_summary(self):
        health = MarketDataHealth()
        health.get_or_create_stream("BTCUSDT", DataType.TRADE)
        summary = health.get_summary()
        assert "total_streams" in summary

    def test_manual_alert(self):
        health = MarketDataHealth()
        alert = health.alert(HealthAlertLevel.WARNING, "test alert", "test_source")
        assert alert.level == HealthAlertLevel.WARNING


class TestMarketDataReporter:
    def test_generate_collection_report(self):
        reporter = MarketDataReporter()
        report = reporter.generate_collection_report("r1", ["BTCUSDT"], [DataType.TRADE])
        assert report.report_id == "r1"
        assert "BTCUSDT" in report.symbols

    def test_format_report_text(self):
        reporter = MarketDataReporter()
        report = reporter.generate_collection_report("r1", ["BTCUSDT"], [DataType.TRADE])
        text = reporter.format_report_text(report)
        assert "Market Data Collection Report" in text

    def test_generate_daily_summary(self):
        reporter = MarketDataReporter()
        summary = reporter.generate_daily_summary("2024-01-01")
        assert summary["date"] == "2024-01-01"


class TestMarketDataScheduler:
    def test_add_and_run_task(self):
        scheduler = MarketDataScheduler()
        results = {"count": 0}
        def callback():
            results["count"] += 1
        task = ScheduledTask(task_id="t1", name="test", schedule_type=ScheduleType.INTERVAL,
                            interval_ms=100, callback=callback)
        scheduler.add_task(task)
        run_result = scheduler.run_pending()
        assert run_result["run"] == 1
        assert results["count"] == 1

    def test_get_summary(self):
        scheduler = MarketDataScheduler()
        summary = scheduler.get_summary()
        assert "total_tasks" in summary

    def test_pause_resume(self):
        scheduler = MarketDataScheduler()
        task = ScheduledTask(task_id="t1", name="test", schedule_type=ScheduleType.INTERVAL,
                            interval_ms=100, callback=lambda: None)
        scheduler.add_task(task)
        assert scheduler.pause_task("t1")
        assert scheduler.resume_task("t1")

    def test_cancel(self):
        scheduler = MarketDataScheduler()
        task = ScheduledTask(task_id="t1", name="test", schedule_type=ScheduleType.INTERVAL,
                            interval_ms=100, callback=lambda: None)
        scheduler.add_task(task)
        assert scheduler.cancel_task("t1")


class TestHistoricalDataCollector:
    def test_create_collector(self):
        config = CollectionConfig(symbols=["BTCUSDT"], max_history_days=30)
        collector = HistoricalDataCollector(config=config)
        assert collector.config.max_history_days == 30

    def test_get_progress(self):
        collector = HistoricalDataCollector()
        progress = collector.get_progress()
        assert progress.status == CollectionStatus.IDLE

    def test_reset(self):
        collector = HistoricalDataCollector()
        collector.reset()
        assert collector.get_status() == CollectionStatus.IDLE


class TestWebSocketCollector:
    def test_create_collector(self):
        config = WebSocketConfig(symbols=["BTCUSDT"])
        collector = WebSocketCollector(config=config)
        assert collector.config.symbols == ["BTCUSDT"]

    def test_get_stats(self):
        collector = WebSocketCollector()
        stats = collector.get_stats()
        assert "state" in stats
        assert "processed_count" in stats

    def test_process_message(self):
        collector = WebSocketCollector()
        msg = '{"E": 1700000000000, "p": "50000.0", "q": "1.5", "m": false, "a": 12345}'
        event = collector.process_message(msg, ExchangeName.BINANCE, "BTCUSDT", DataType.TRADE)
        assert event is not None
        assert event.data["price"] == 50000.0

    def test_duplicate_detection(self):
        collector = WebSocketCollector()
        msg = '{"E": 1700000000000, "p": "50000.0", "q": "1.5", "m": false, "a": 12345}'
        collector.process_message(msg, ExchangeName.BINANCE, "BTCUSDT", DataType.TRADE)
        event2 = collector.process_message(msg, ExchangeName.BINANCE, "BTCUSDT", DataType.TRADE)
        assert event2 is None
        assert collector.get_stats()["duplicate_count"] == 1

    def test_reset(self):
        collector = WebSocketCollector()
        collector.reset()
        assert collector.get_state() == WebSocketState.DISCONNECTED


class TestMarketDataSupervisor:
    def test_create_supervisor(self):
        supervisor = MarketDataSupervisor()
        assert supervisor is not None

    def test_initialize(self):
        supervisor = MarketDataSupervisor()
        assert supervisor.initialize()

    def test_get_status(self):
        supervisor = MarketDataSupervisor()
        supervisor.initialize()
        status = supervisor.get_status()
        assert "initialized" in status
        assert "config" in status

    def test_run_health_check(self):
        supervisor = MarketDataSupervisor()
        supervisor.initialize()
        health = supervisor.run_health_check()
        assert isinstance(health, dict)

    def test_reset(self):
        supervisor = MarketDataSupervisor()
        supervisor.initialize()
        supervisor.reset()
        status = supervisor.get_status()
        assert not status["initialized"]


# ── Microstructure Intelligence Tests ───────────────────────────────────────

class TestMicrostructureEngine:
    def test_compute_features(self):
        engine = MicrostructureEngine()
        book = {"symbol": "BTCUSDT", "bids": [[100.0, 5.0], [99.0, 3.0]], "asks": [[101.0, 4.0], [102.0, 2.0]]}
        trades = [{"price": 100.5, "quantity": 1.0, "side": "BUY"}]
        fv = engine.compute_features(book, trades)
        assert fv.symbol == "BTCUSDT"
        assert "best_bid" in fv.features
        assert "microprice" in fv.features
        assert fv.features["best_bid"] == 100.0

    def test_feature_availability(self):
        engine = MicrostructureEngine()
        book = {"symbol": "BTCUSDT", "bids": [[100.0, 5.0]], "asks": [[101.0, 4.0]]}
        fv = engine.compute_features(book, [])
        assert fv.availability.get("best_bid") == FeatureAvailability.AVAILABLE
        assert fv.availability.get("executed_buy_volume") == FeatureAvailability.MISSING_DATA

    def test_get_latest_features(self):
        engine = MicrostructureEngine()
        book = {"symbol": "BTCUSDT", "bids": [[100.0, 5.0]], "asks": [[101.0, 4.0]]}
        engine.compute_features(book, [])
        latest = engine.get_latest_features("BTCUSDT")
        assert latest is not None

    def test_reset(self):
        engine = MicrostructureEngine()
        book = {"symbol": "BTCUSDT", "bids": [[100.0, 5.0]], "asks": [[101.0, 4.0]]}
        engine.compute_features(book, [])
        engine.reset("BTCUSDT")
        assert engine.get_latest_features("BTCUSDT") is None

    def test_multi_level_obi(self):
        engine = MicrostructureEngine()
        book = {"symbol": "BTCUSDT", "bids": [[100.0, 5.0], [99.0, 3.0]], "asks": [[101.0, 4.0], [102.0, 2.0]]}
        fv = engine.compute_features(book, [])
        assert "multi_level_obi" in fv.features

    def test_vwap(self):
        engine = MicrostructureEngine()
        book = {"symbol": "BTCUSDT", "bids": [[100.0, 5.0]], "asks": [[101.0, 4.0]]}
        trades = [{"price": 100.5, "quantity": 1.0, "side": "BUY"}, {"price": 100.3, "quantity": 0.5, "side": "SELL"}]
        fv = engine.compute_features(book, trades)
        assert "vwap" in fv.features


# ── Paper Autopilot Tests ──────────────────────────────────────────────────

class TestPaperPortfolio:
    def test_create_portfolio(self):
        portfolio = PaperPortfolio(initial_capital=10000.0)
        assert portfolio.cash == 10000.0
        assert portfolio.total_value == 10000.0

    def test_submit_buy_order(self):
        portfolio = PaperPortfolio(initial_capital=10000.0)
        portfolio.update_prices({"BTCUSDT": 50000.0})
        order = portfolio.submit_order("BTCUSDT", OrderSide.BUY, 0.01, OrderType.MARKET, 50000.0)
        assert order.status == OrderStatus.FILLED
        assert order.filled_quantity == 0.01
        assert "BTCUSDT" in portfolio.positions

    def test_submit_sell_order(self):
        portfolio = PaperPortfolio(initial_capital=10000.0)
        portfolio.update_prices({"BTCUSDT": 50000.0})
        portfolio.submit_order("BTCUSDT", OrderSide.BUY, 0.01, OrderType.MARKET, 50000.0)
        portfolio.update_prices({"BTCUSDT": 51000.0})
        order = portfolio.submit_order("BTCUSDT", OrderSide.SELL, 0.01, OrderType.MARKET, 51000.0)
        assert order.status == OrderStatus.FILLED

    def test_update_prices(self):
        portfolio = PaperPortfolio(initial_capital=10000.0)
        portfolio.update_prices({"BTCUSDT": 50000.0})
        portfolio.submit_order("BTCUSDT", OrderSide.BUY, 0.01, OrderType.MARKET, 50000.0)
        portfolio.update_prices({"BTCUSDT": 51000.0})
        pos = portfolio.get_position("BTCUSDT")
        assert pos is not None
        assert pos.unrealized_pnl > 0

    def test_get_summary(self):
        portfolio = PaperPortfolio(initial_capital=10000.0)
        summary = portfolio.get_summary()
        assert "cash" in summary
        assert "total_value" in summary
        assert "total_pnl" in summary

    def test_drawdown_tracking(self):
        portfolio = PaperPortfolio(initial_capital=10000.0)
        portfolio.update_prices({"BTCUSDT": 50000.0})
        portfolio.submit_order("BTCUSDT", OrderSide.BUY, 0.01, OrderType.MARKET, 50000.0)
        portfolio.update_prices({"BTCUSDT": 40000.0})
        assert portfolio.current_drawdown > 0

    def test_event_ledger(self):
        portfolio = PaperPortfolio(initial_capital=10000.0)
        portfolio.update_prices({"BTCUSDT": 50000.0})
        portfolio.submit_order("BTCUSDT", OrderSide.BUY, 0.01, OrderType.MARKET, 50000.0)
        assert len(portfolio.event_ledger) > 0

    def test_reset(self):
        portfolio = PaperPortfolio(initial_capital=10000.0)
        portfolio.update_prices({"BTCUSDT": 50000.0})
        portfolio.submit_order("BTCUSDT", OrderSide.BUY, 0.01, OrderType.MARKET, 50000.0)
        portfolio.reset()
        assert portfolio.cash == 10000.0
        assert len(portfolio.positions) == 0

    def test_reject_no_price(self):
        portfolio = PaperPortfolio(initial_capital=10000.0)
        order = portfolio.submit_order("BTCUSDT", OrderSide.BUY, 0.1, OrderType.MARKET)
        assert order.status == OrderStatus.REJECTED

    def test_fees_applied(self):
        portfolio = PaperPortfolio(initial_capital=10000.0, fee_bps=10.0)
        portfolio.update_prices({"BTCUSDT": 50000.0})
        order = portfolio.submit_order("BTCUSDT", OrderSide.BUY, 0.01, OrderType.MARKET, 50000.0)
        assert order.fees > 0


# ── Autopilot Supervisor Tests ──────────────────────────────────────────────

class TestAutopilotSupervisor:
    def test_create_supervisor(self):
        supervisor = AutopilotSupervisor()
        assert supervisor is not None

    def test_initialize(self):
        supervisor = AutopilotSupervisor()
        assert supervisor.initialize()

    def test_get_status(self):
        supervisor = AutopilotSupervisor()
        supervisor.initialize()
        status = supervisor.get_status()
        assert "state" in status
        assert "mode" in status

    def test_set_mode(self):
        supervisor = AutopilotSupervisor()
        supervisor.initialize()
        assert supervisor.set_mode(OperatingMode.RESEARCH)
        assert supervisor.get_mode() == OperatingMode.RESEARCH

    def test_register_component(self):
        supervisor = AutopilotSupervisor()
        supervisor.initialize()
        supervisor.register_component("test", {"name": "test"})
        assert supervisor.get_component("test") is not None

    def test_audit_records(self):
        supervisor = AutopilotSupervisor()
        supervisor.initialize()
        records = supervisor.get_audit_records()
        assert len(records) > 0

    def test_safe_shutdown(self):
        supervisor = AutopilotSupervisor()
        supervisor.initialize()
        assert supervisor.safe_shutdown()
        assert supervisor.get_state() == AutopilotState.STOPPED

    def test_start_stop(self):
        supervisor = AutopilotSupervisor()
        supervisor.initialize()
        assert supervisor.start()
        time.sleep(0.1)
        assert supervisor.pause()
        assert supervisor.get_state() == AutopilotState.PAUSED

    def test_reset(self):
        supervisor = AutopilotSupervisor()
        supervisor.initialize()
        supervisor.reset()
        assert supervisor.get_state() == AutopilotState.UNINITIALIZED

    def test_add_task(self):
        supervisor = AutopilotSupervisor()
        supervisor.initialize()
        supervisor.add_task({"type": "research", "name": "test_task"})
        status = supervisor.get_status()
        assert status["task_queue_size"] == 1

    def test_operating_modes(self):
        assert OperatingMode.OBSERVE.value == "OBSERVE"
        assert OperatingMode.SAFE_SHUTDOWN.value == "SAFE_SHUTDOWN"
        assert len(OperatingMode) == 8


class TestAutopilotConfig:
    def test_default_config(self):
        config = AutopilotConfig()
        assert config.target_capital == 1000000.0
        assert config.horizon_days == 10

    def test_to_dict(self):
        config = AutopilotConfig()
        d = config.to_dict()
        assert "target_capital" in d
        assert "horizon_days" in d


class TestMicrostructureConfig:
    def test_default_config(self):
        config = MicrostructureConfig()
        assert config.levels == 20
        assert config.warmup_periods == 10

    def test_to_dict(self):
        config = MicrostructureConfig()
        d = config.to_dict()
        assert "levels" in d
        assert "warmup_periods" in d


class TestFeatureVector:
    def test_to_dict(self):
        fv = FeatureVector(timestamp_ms=1000, symbol="BTCUSDT", features={"a": 1.0})
        d = fv.to_dict()
        assert d["symbol"] == "BTCUSDT"
        assert "features" in d
