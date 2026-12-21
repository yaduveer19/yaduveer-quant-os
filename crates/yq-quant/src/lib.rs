//! Quant formula library (Rust reference, Phase 1 subset).
//!
//! Formula IDs refer to docs/QUANT_FORMULA_CATALOG.md. Every function returns
//! `None` for missing or invalid inputs instead of inventing a value. Unit tests
//! check the verified Phase 0 examples (same values as scripts/phase0_formula_check.py).

/// QF-001: spread = ask - bid. None on crossed or one-sided book.
pub fn spread(best_bid: f64, best_ask: f64) -> Option<f64> {
    if !best_bid.is_finite() || !best_ask.is_finite() || best_ask <= best_bid {
        return None;
    }
    Some(best_ask - best_bid)
}

/// QF-002: mid = (ask + bid) / 2.
pub fn mid_price(best_bid: f64, best_ask: f64) -> Option<f64> {
    if !best_bid.is_finite() || !best_ask.is_finite() || best_ask < best_bid {
        return None;
    }
    Some((best_ask + best_bid) / 2.0)
}

/// QF-003: microprice = (P_a * Q_b + P_b * Q_a) / (Q_b + Q_a).
pub fn microprice(best_bid: f64, bid_qty: f64, best_ask: f64, ask_qty: f64) -> Option<f64> {
    if !best_bid.is_finite() || !bid_qty.is_finite() || !best_ask.is_finite() || !ask_qty.is_finite() {
        return None;
    }
    if best_ask <= best_bid || bid_qty <= 0.0 || ask_qty <= 0.0 {
        return None;
    }
    Some((best_ask * bid_qty + best_bid * ask_qty) / (bid_qty + ask_qty))
}

/// QF-004: order book imbalance = (B - A) / (B + A), range [-1, 1].
pub fn order_book_imbalance(bid_depth: f64, ask_depth: f64) -> Option<f64> {
    let total = bid_depth + ask_depth;
    if !bid_depth.is_finite() || !ask_depth.is_finite() || total <= 0.0 {
        return None;
    }
    Some((bid_depth - ask_depth) / total)
}

/// QF-005: Cont-Kukanov-Stoikov one-step order flow imbalance.
#[allow(clippy::too_many_arguments)]
pub fn ofi_step(
    pb0: f64, qb0: f64, pa0: f64, qa0: f64,
    pb1: f64, qb1: f64, pa1: f64, qa1: f64,
) -> Option<f64> {
    let vals = [pb0, qb0, pa0, qa0, pb1, qb1, pa1, qa1];
    if vals.iter().any(|v| !v.is_finite()) {
        return None;
    }
    let e_bid = (if pb1 >= pb0 { qb1 } else { 0.0 }) - (if pb1 <= pb0 { qb0 } else { 0.0 });
    let e_ask = -(if pa1 <= pa0 { qa1 } else { 0.0 }) + (if pa1 >= pa0 { qa0 } else { 0.0 });
    Some(e_bid + e_ask)
}

/// QF-030 style: close-to-close realised volatility = sqrt(sum of squared log returns).
pub fn realized_volatility(prices: &[f64]) -> Option<f64> {
    if prices.len() < 2 || prices.iter().any(|p| !p.is_finite() || *p <= 0.0) {
        return None;
    }
    let sum: f64 = prices.windows(2).map(|w| (w[1] / w[0]).ln().powi(2)).sum();
    Some(sum.sqrt())
}

/// Parkinson single-bar volatility estimator.
pub fn parkinson_vol(high: f64, low: f64) -> Option<f64> {
    if !high.is_finite() || !low.is_finite() || low <= 0.0 || high < low {
        return None;
    }
    Some(((high / low).ln().powi(2) / (4.0 * std::f64::consts::LN_2)).sqrt())
}

/// Expectancy = p*W - (1-p)*L - cost.
pub fn expectancy(win_prob: f64, avg_win: f64, avg_loss: f64, cost: f64) -> f64 {
    win_prob * avg_win - (1.0 - win_prob) * avg_loss - cost
}

/// Kelly fraction = p - (1-p)/b, with b = win/loss.
pub fn kelly_fraction(win_prob: f64, win: f64, loss: f64) -> Option<f64> {
    if loss <= 0.0 || !win.is_finite() || !loss.is_finite() {
        return None;
    }
    let b = win / loss;
    Some(win_prob - (1.0 - win_prob) / b)
}

/// Required per-trade net growth to go from 1 to `multiple` in `trades` steps.
pub fn required_growth_per_trade(multiple: f64, trades: u32) -> Option<f64> {
    if multiple <= 0.0 || trades == 0 || !multiple.is_finite() {
        return None;
    }
    Some(multiple.powf(1.0 / trades as f64) - 1.0)
}

/// Expected log-growth per trade for fractional win/loss.
pub fn log_growth_per_trade(win_prob: f64, win_frac: f64, loss_frac: f64) -> Option<f64> {
    if !(0.0..1.0).contains(&loss_frac) || win_frac <= 0.0 || !(0.0..=1.0).contains(&win_prob) {
        return None;
    }
    let mut g = 0.0;
    if win_prob > 0.0 {
        g += win_prob * (1.0 + win_frac).ln();
    }
    if win_prob < 1.0 {
        g += (1.0 - win_prob) * (1.0 - loss_frac).ln();
    }
    Some(g)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn approx(a: f64, b: f64, tol: f64) {
        assert!((a - b).abs() <= tol, "got {a}, expected {b} (tol {tol})");
    }

    #[test]
    fn phase0_examples() {
        approx(spread(100.0, 100.10).unwrap(), 0.10, 1e-9);
        approx(mid_price(100.0, 100.10).unwrap(), 100.05, 1e-9);
        approx(microprice(100.0, 2.0, 100.10, 1.0).unwrap(), 100.066667, 1e-5);
        approx(order_book_imbalance(120.0, 80.0).unwrap(), 0.20, 1e-9);
        approx(ofi_step(100.00, 5.0, 100.10, 4.0, 100.05, 6.0, 100.10, 3.0).unwrap(), 7.0, 1e-9);
        approx(realized_volatility(&[100.0, 101.0, 100.5, 102.0]).unwrap(), 0.018524, 1e-5);
        approx(parkinson_vol(102.0, 98.0).unwrap(), 0.024026, 1e-5);
        approx(expectancy(0.55, 40.0, 20.0, 5.0), 8.0, 1e-9);
        approx(kelly_fraction(0.55, 40.0, 20.0).unwrap(), 0.325, 1e-9);
        let multiple = 1_000_000.0 / (1000.0 / 90.0);
        approx(multiple, 90_000.0, 1.0);
        let g = required_growth_per_trade(multiple, 100).unwrap();
        approx(g * 100.0, 12.0837, 1e-4);
        let r = log_growth_per_trade(0.85, 0.03, 0.01).unwrap();
        approx(90000.0_f64.ln() / r, 483.0, 1.0);
    }

    #[test]
    fn edge_cases_return_none() {
        assert_eq!(microprice(100.0, 0.0, 100.10, 1.0), None);
        assert_eq!(microprice(100.10, 1.0, 100.0, 1.0), None);
        assert_eq!(spread(100.10, 100.0), None);
        assert_eq!(order_book_imbalance(0.0, 0.0), None);
        assert_eq!(realized_volatility(&[100.0]), None);
        assert_eq!(parkinson_vol(98.0, 102.0), None);
        assert_eq!(kelly_fraction(0.55, 40.0, 0.0), None);
        assert_eq!(required_growth_per_trade(90000.0, 0), None);
        assert_eq!(log_growth_per_trade(0.5, 0.02, 1.0), None);
        assert_eq!(ofi_step(f64::NAN, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0), None);
    }

    #[test]
    fn obi_stays_in_range() {
        for b in [0.0, 1.0, 10.0, 1000.0] {
            for a in [0.0, 1.0, 10.0, 1000.0] {
                if b + a == 0.0 {
                    continue;
                }
                let v = order_book_imbalance(b, a).unwrap();
                assert!((-1.0..=1.0).contains(&v));
            }
        }
    }
}
