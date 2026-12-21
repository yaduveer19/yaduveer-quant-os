//! YADUVEER QUANT AI core types (Phase 1 skeleton).
//!
//! Mirrors docs/MARKET_DATA_SCHEMA.md and docs/AGENT_SWARM_SPEC.md. Phase 1 keeps
//! this crate dependency-free so `cargo check` works on the target laptop without
//! a large download. Serde/serialization is added in Phase 3 with the adapters.
//! Live trading is locked in this phase.

/// Schema version of the event envelope.
pub const SCHEMA_VERSION: &str = "0.1.0";
/// Phase 1 hard lock. The Rust core never places live orders in this phase.
pub const LIVE_TRADING_LOCKED: bool = true;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Venue {
    Binance,
    Bybit,
    Okx,
    Hyperliquid,
    Deribit,
    VendorCoinglass,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MarketType {
    Spot,
    PerpUsdt,
    PerpUsdc,
    PerpInverse,
    FuturesUsdt,
    Option,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EventType {
    Trade,
    Bbo,
    BookSnapshot,
    BookDelta,
    Funding,
    OpenInterest,
    Liquidation,
    DataQuality,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum QualityStatus {
    Ok,
    Degraded,
    Stale,
    Gap,
    Invalid,
    Partial,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Side {
    Buy,
    Sell,
}

impl Side {
    pub fn sign(self) -> f64 {
        match self {
            Side::Buy => 1.0,
            Side::Sell => -1.0,
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct DataQuality {
    pub status: QualityStatus,
    pub confidence: f64,
    pub latency_ms: Option<i64>,
}

impl DataQuality {
    pub fn ok() -> Self {
        Self { status: QualityStatus::Ok, confidence: 1.0, latency_ms: None }
    }
}

/// Common event envelope. Exchange and receive timestamps stay separate.
#[derive(Debug, Clone, PartialEq)]
pub struct EventEnvelope {
    pub schema_version: &'static str,
    pub venue: Venue,
    pub market_type: MarketType,
    pub symbol: String,
    pub event_type: EventType,
    pub exchange_ts_ms: Option<i64>,
    pub receive_ts_ms: i64,
    pub sequence_id: Option<i64>,
    pub data_quality: DataQuality,
}

impl EventEnvelope {
    pub fn new(
        venue: Venue,
        market_type: MarketType,
        symbol: impl Into<String>,
        event_type: EventType,
        exchange_ts_ms: Option<i64>,
        receive_ts_ms: i64,
        sequence_id: Option<i64>,
    ) -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            venue,
            market_type,
            symbol: symbol.into(),
            event_type,
            exchange_ts_ms,
            receive_ts_ms,
            sequence_id,
            data_quality: DataQuality::ok(),
        }
    }

    /// Feed latency: receive time minus exchange time, when the venue provides time.
    pub fn latency_ms(&self) -> Option<i64> {
        self.exchange_ts_ms.map(|ex| self.receive_ts_ms - ex)
    }

    /// Basic schema validation. Empty symbols and negative latencies are rejected.
    pub fn validate(&self) -> Result<(), &'static str> {
        if self.symbol.trim().is_empty() {
            return Err("EMPTY_SYMBOL");
        }
        if self.schema_version.is_empty() {
            return Err("EMPTY_SCHEMA_VERSION");
        }
        if let Some(lat) = self.latency_ms() {
            if lat < 0 {
                return Err("NEGATIVE_LATENCY_CLOCK_SKEW");
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn envelope_keeps_exchange_and_receive_time_separate() {
        let ev = EventEnvelope::new(
            Venue::Binance,
            MarketType::PerpUsdt,
            "BTCUSDT",
            EventType::Bbo,
            Some(1_000),
            1_074,
            Some(42),
        );
        assert_eq!(ev.latency_ms(), Some(74));
        assert_eq!(ev.schema_version, "0.1.0");
        assert!(ev.validate().is_ok());
        assert_eq!(ev.exchange_ts_ms, Some(1_000));
        assert_eq!(ev.receive_ts_ms, 1_074);
    }

    #[test]
    fn validation_rejects_bad_events() {
        let mut ev = EventEnvelope::new(
            Venue::Bybit,
            MarketType::PerpUsdt,
            "  ",
            EventType::Trade,
            None,
            10,
            None,
        );
        assert_eq!(ev.validate(), Err("EMPTY_SYMBOL"));
        ev.symbol = "ETHUSDT".into();
        ev.exchange_ts_ms = Some(200);
        ev.receive_ts_ms = 100;
        assert_eq!(ev.validate(), Err("NEGATIVE_LATENCY_CLOCK_SKEW"));
    }

    #[test]
    fn phase_one_is_locked() {
        assert!(LIVE_TRADING_LOCKED);
        assert_eq!(Side::Buy.sign(), 1.0);
        assert_eq!(Side::Sell.sign(), -1.0);
    }
}
