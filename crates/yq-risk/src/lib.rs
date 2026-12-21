//! Deterministic Risk Engine (Rust reference, Phase 1 subset).
//!
//! Mirrors docs/RISK_ENGINE_SPEC.md and the Python implementation in python/yq/risk.py.
//! Final veto, fail-closed, live trading hard-locked. Phase 1 does not place orders.

pub const MAINT_MARGIN_RATE: f64 = 0.004;

#[derive(Debug, Clone)]
pub struct RiskLimits {
    pub risk_per_trade_pct: f64,
    pub max_daily_loss_pct: f64,
    pub max_drawdown_pct: f64,
    pub max_leverage: f64,
    pub max_open_positions: u32,
    pub max_notional_per_trade: f64,
    pub min_notional: f64,
    pub min_rr_net: f64,
    pub taker_fee_bps: f64,
    pub slippage_bps: f64,
    pub stale_after_ms: i64,
    pub min_liq_distance_stops: f64,
    pub min_liq_distance_pct: f64,
    pub live_locked: bool,
}

impl Default for RiskLimits {
    fn default() -> Self {
        Self {
            risk_per_trade_pct: 0.5,
            max_daily_loss_pct: 2.0,
            max_drawdown_pct: 10.0,
            max_leverage: 3.0,
            max_open_positions: 3,
            max_notional_per_trade: 1000.0,
            min_notional: 1.0,
            min_rr_net: 1.2,
            taker_fee_bps: 5.0,
            slippage_bps: 2.0,
            stale_after_ms: 15_000,
            min_liq_distance_stops: 5.0,
            min_liq_distance_pct: 2.0,
            live_locked: true,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DecisionSide {
    Buy,
    Sell,
    NoTrade,
}

#[derive(Debug, Clone)]
pub struct Decision {
    pub symbol: String,
    pub side: DecisionSide,
    pub entry: Option<f64>,
    pub stop: Option<f64>,
    pub target: Option<f64>,
    pub confidence: Option<f64>,
}

#[derive(Debug, Clone, Default)]
pub struct AccountState {
    pub equity: f64,
    pub peak_equity: f64,
    pub drawdown_pct: f64,
    pub daily_pnl_pct: f64,
    pub open_positions: u32,
    pub open_symbols: Vec<String>,
    pub kill_switch: bool,
}

#[derive(Debug, Clone, Default)]
pub struct DataQualityState {
    pub status_ok: bool,
    pub age_ms: Option<i64>,
    pub spread_bps: Option<f64>,
}

#[derive(Debug, Clone, Default)]
pub struct Verdict {
    pub approved: bool,
    pub no_trade: bool,
    pub rejects: Vec<&'static str>,
    pub qty: f64,
    pub notional_usd: f64,
    pub risk_amount_usd: f64,
    pub rr_net: Option<f64>,
    pub ev_r: Option<f64>,
    pub leverage_used: f64,
    pub binding_constraint: Option<&'static str>,
}

impl Verdict {
    fn reject(&mut self, code: &'static str) {
        if !self.rejects.contains(&code) {
            self.rejects.push(code);
        }
    }
}

/// Evaluate a council decision. Any failed check rejects the trade (fail-closed).
pub fn evaluate(
    decision: &Decision,
    account: &AccountState,
    dq: &DataQualityState,
    limits: &RiskLimits,
    now_ms: i64,
    cooldown_until_ms: i64,
) -> Verdict {
    let mut v = Verdict::default();
    if limits.live_locked {
        v.reject("LIVE_LOCKED_PHASE1");
    }
    if account.kill_switch {
        v.reject("KILL_SWITCH_ACTIVE");
    }
    if account.drawdown_pct >= limits.max_drawdown_pct {
        v.reject("MAX_DRAWDOWN_HALT");
    }
    if account.daily_pnl_pct <= -limits.max_daily_loss_pct {
        v.reject("DAILY_LOSS_HALT");
    }
    if cooldown_until_ms > now_ms {
        v.reject("LOSS_STREAK_COOLDOWN");
    }
    if !dq.status_ok {
        v.reject("DATA_QUALITY_BLOCK");
    }
    match dq.age_ms {
        None => v.reject("BOOK_FRESHNESS_UNKNOWN"),
        Some(age) if age > limits.stale_after_ms => v.reject("STALE_DATA"),
        _ => {}
    }
    match dq.spread_bps {
        None => v.reject("SPREAD_UNKNOWN"),
        Some(sp) if sp > 8.0 => v.reject("SPREAD_TOO_WIDE"),
        _ => {}
    }
    if decision.side == DecisionSide::NoTrade {
        v.no_trade = true;
        v.rejects = vec!["NO_COUNCIL_TRADE"];
        return v;
    }
    if account.equity <= 0.0 {
        v.reject("NO_EQUITY");
        return v;
    }
    if account.open_positions >= limits.max_open_positions {
        v.reject("MAX_OPEN_POSITIONS");
    }
    if account.open_symbols.iter().any(|s| s == &decision.symbol) {
        v.reject("POSITION_ALREADY_OPEN");
    }
    let (entry, stop, target, confidence) = match (decision.entry, decision.stop, decision.target, decision.confidence) {
        (Some(e), Some(s), Some(t), Some(c)) if e.is_finite() && s.is_finite() && t.is_finite() && c.is_finite() => (e, s, t, c),
        _ => {
            v.reject("MISSING_RISK_INPUTS");
            return v;
        }
    };
    if entry <= 0.0 {
        v.reject("INVALID_STOP_DISTANCE");
        return v;
    }
    let valid_levels = match decision.side {
        DecisionSide::Buy => stop < entry && entry < target,
        DecisionSide::Sell => target < entry && entry < stop,
        DecisionSide::NoTrade => false,
    };
    if !valid_levels {
        v.reject("INVALID_STOP_OR_TARGET");
    }
    let stop_dist = (entry - stop).abs();
    let target_dist = (target - entry).abs();
    if stop_dist <= 0.0 {
        v.reject("INVALID_STOP_DISTANCE");
        return v;
    }
    let fee_bps = limits.taker_fee_bps;
    let slip_bps = limits.slippage_bps;
    let cost_price = entry * 2.0 * (fee_bps + slip_bps) / 10_000.0;
    let rr_net = (target_dist - cost_price) / (stop_dist + cost_price);
    let ev_r = confidence * rr_net - (1.0 - confidence);
    v.rr_net = Some(rr_net);
    v.ev_r = Some(ev_r);
    if rr_net < limits.min_rr_net {
        v.reject("RR_AFTER_COSTS_TOO_LOW");
    }
    if ev_r <= 0.0 {
        v.reject("NEGATIVE_EXPECTED_VALUE");
    }
    let risk_amount = account.equity * limits.risk_per_trade_pct / 100.0;
    v.risk_amount_usd = risk_amount;
    let per_unit_loss = stop_dist + entry * 2.0 * (fee_bps + slip_bps) / 10_000.0;
    let mut qty = risk_amount / per_unit_loss;
    let mut binding = "risk_budget";
    let caps: [(&str, f64); 4] = [
        ("notional_cap", limits.max_notional_per_trade / entry),
        ("leverage_cap", account.equity * limits.max_leverage / entry),
        ("margin_cap", account.equity * 0.8 * limits.max_leverage / entry),
        ("liquidation_buffer_cap", {
            let liq_min_frac = (limits.min_liq_distance_pct / 100.0)
                .max(limits.min_liq_distance_stops * stop_dist / entry);
            account.equity / (liq_min_frac + MAINT_MARGIN_RATE) / entry
        }),
    ];
    for (name, cap) in caps {
        if cap < qty {
            qty = cap;
            binding = name;
        }
    }
    qty = (qty.max(0.0) * 1_000_000.0).floor() / 1_000_000.0;
    let notional = qty * entry;
    v.qty = qty;
    v.notional_usd = notional;
    v.binding_constraint = Some(binding);
    if qty <= 0.0 || notional < limits.min_notional {
        v.reject("BELOW_MIN_NOTIONAL");
        return v;
    }
    v.leverage_used = notional / account.equity;
    let liq_min_frac = (limits.min_liq_distance_pct / 100.0).max(limits.min_liq_distance_stops * stop_dist / entry);
    let liq_dist_frac = 1.0 / v.leverage_used - MAINT_MARGIN_RATE;
    if liq_dist_frac < liq_min_frac - 1e-9 {
        v.reject("LIQUIDATION_BUFFER_INSUFFICIENT");
    }
    let est_loss = qty * per_unit_loss;
    if est_loss > risk_amount * 1.02 {
        v.reject("RISK_BUDGET_EXCEEDED");
    }
    v.approved = v.rejects.is_empty();
    v
}

#[cfg(test)]
mod tests {
    use super::*;

    fn limits() -> RiskLimits {
        RiskLimits::default()
    }

    fn decision(side: DecisionSide) -> Decision {
        Decision {
            symbol: "TESTUSDT".into(),
            side,
            entry: Some(100.0),
            stop: Some(99.0),
            target: Some(103.0),
            confidence: Some(0.65),
        }
    }

    fn account() -> AccountState {
        AccountState { equity: 1000.0, peak_equity: 1000.0, ..Default::default() }
    }

    fn dq() -> DataQualityState {
        DataQualityState { status_ok: true, age_ms: Some(500), spread_bps: Some(1.5) }
    }

    #[test]
    fn clean_trade_is_approved_and_sized() {
        let v = evaluate(&decision(DecisionSide::Buy), &account(), &dq(), &limits(), 1000, 0);
        // Phase 1 live lock is always present, so approval is false until Phase 3+.
        assert!(!v.approved);
        assert!(v.rejects.contains(&"LIVE_LOCKED_PHASE1"));
        assert!(v.qty > 0.0);
        assert!(v.notional_usd <= 1000.0);
        assert!(v.rr_net.unwrap() >= 1.2);
        assert!(v.ev_r.unwrap() > 0.0);
        assert!(v.leverage_used <= 3.0);
    }

    #[test]
    fn unlocked_paper_path_can_approve() {
        let mut lim = limits();
        lim.live_locked = false;
        let v = evaluate(&decision(DecisionSide::Buy), &account(), &dq(), &lim, 1000, 0);
        assert!(v.rejects.is_empty(), "unexpected rejects: {:?}", v.rejects);
        assert!(v.approved);
        assert_eq!(v.binding_constraint, Some("risk_budget"));
    }

    #[test]
    fn vetoes_work() {
        let mut lim = limits();
        lim.live_locked = false;
        let mut acc = account();
        acc.kill_switch = true;
        let v = evaluate(&decision(DecisionSide::Sell), &acc, &dq(), &lim, 1000, 0);
        assert!(v.rejects.contains(&"KILL_SWITCH_ACTIVE"));

        let acc2 = account();
        let stale = DataQualityState { status_ok: true, age_ms: Some(99_999), spread_bps: Some(1.0) };
        let v2 = evaluate(&decision(DecisionSide::Sell), &acc2, &stale, &lim, 1000, 0);
        assert!(v2.rejects.contains(&"STALE_DATA"));
        assert!(!v2.approved);

        let mut acc3 = account();
        acc3.open_positions = 3;
        let v3 = evaluate(&decision(DecisionSide::Buy), &acc3, &dq(), &lim, 1000, 0);
        assert!(v3.rejects.contains(&"MAX_OPEN_POSITIONS"));

        let v4 = evaluate(&decision(DecisionSide::NoTrade), &account(), &dq(), &lim, 1000, 0);
        assert!(v4.no_trade);
        assert_eq!(v4.rejects, vec!["NO_COUNCIL_TRADE"]);
    }

    #[test]
    fn bad_levels_and_low_rr_are_rejected() {
        let mut lim = limits();
        lim.live_locked = false;
        let mut d = decision(DecisionSide::Buy);
        d.target = Some(100.3);
        d.stop = Some(99.9);
        let v = evaluate(&d, &account(), &dq(), &lim, 1000, 0);
        assert!(v.rejects.contains(&"RR_AFTER_COSTS_TOO_LOW"));
        let mut d2 = decision(DecisionSide::Buy);
        d2.stop = Some(101.0);
        let v2 = evaluate(&d2, &account(), &dq(), &lim, 1000, 0);
        assert!(v2.rejects.contains(&"INVALID_STOP_OR_TARGET"));
    }
}
