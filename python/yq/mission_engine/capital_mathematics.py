from __future__ import annotations
import math
from typing import Any, Dict, List, Optional

FX_UNAVAILABLE = "FX_RATE_UNAVAILABLE"
DEFAULT_PLACEHOLDER_INR_PER_USD = 83.0


def compute_starting_capital_usd(starting_capital_inr: float, inr_per_usd: float) -> float:
    if inr_per_usd <= 0:
        raise ValueError("USD/INR rate must be positive.")
    return round(starting_capital_inr / inr_per_usd, 6)


def compute_required_daily_return(starting_capital_usd: float, target_capital_usd: float, n_days: int = 10) -> float:
    if starting_capital_usd <= 0 or target_capital_usd <= 0 or n_days <= 0:
        return 0.0
    multiple = target_capital_usd / starting_capital_usd
    return multiple ** (1.0 / n_days) - 1


def compute_required_total_return(starting_capital_usd: float, target_capital_usd: float) -> float:
    if starting_capital_usd <= 0:
        return 0.0
    multiple = target_capital_usd / starting_capital_usd
    return (multiple - 1.0) * 100.0


def compute_required_per_trade_return(starting_capital_usd: float, target_capital_usd: float, n_trades: int) -> float:
    if starting_capital_usd <= 0 or target_capital_usd <= 0 or n_trades <= 0:
        return 0.0
    multiple = target_capital_usd / starting_capital_usd
    return multiple ** (1.0 / n_trades) - 1


def compute_hourly_return_from_daily(daily_return: float) -> Optional[float]:
    if daily_return is None or daily_return < -1.0:
        return None
    try:
        return (1.0 + daily_return) ** (1.0 / 24.0) - 1.0
    except (ValueError, OverflowError):
        return None


def compute_fees_estimate(n_trades: int, fee_per_trade_bps: float = 10.0) -> float:
    if n_trades <= 0:
        return 0.0
    notional_per_trade = 1_000.0 / n_trades
    fee_usd = notional_per_trade * (fee_per_trade_bps / 10_000.0) * n_trades
    return round(fee_usd, 4)


def compute_slippage_estimate(n_trades: int, slippage_per_trade_bps: float = 4.0) -> float:
    if n_trades <= 0:
        return 0.0
    notional_per_trade = 1_000.0 / n_trades
    slippage_usd = notional_per_trade * (slippage_per_trade_bps / 10_000.0) * n_trades
    return round(slippage_usd, 4)


def compute_funding_estimate(n_days: int = 10, funding_bps_per_day: float = 1.0) -> float:
    if n_days <= 0:
        return 0.0
    funding_usd = 1_000.0 * (funding_bps_per_day / 10_000.0) * n_days
    return round(funding_usd, 4)


def compute_market_impact_estimate(n_trades: int, avg_notional_usd: float = 100.0, impact_per_trade_bps: float = 0.5) -> float:
    if n_trades <= 0:
        return 0.0
    impact_usd = avg_notional_usd * (impact_per_trade_bps / 10_000.0) * n_trades
    return round(impact_usd, 4)


def compute_net_required_return_after_costs(required_daily_return_pct: float, estimated_fees_pct: float, estimated_slippage_pct: float, estimated_funding_pct: float, estimated_market_impact_pct: float) -> float:
    total_costs_pct = estimated_fees_pct + estimated_slippage_pct + estimated_funding_pct + estimated_market_impact_pct
    net_return = required_daily_return_pct - total_costs_pct
    return round(net_return, 6)


def validate_required_return(starting_capital_inr: float, target_capital_usd: float, n_days: int = 10, inr_per_usd: float = DEFAULT_PLACEHOLDER_INR_PER_USD, n_trades: int = 0) -> Dict[str, Any]:
    errors: List[str] = []
    warnings: List[str] = []

    if starting_capital_inr is None:
        errors.append("starting_capital_inr is None.")
        starting_capital_inr = 0.0
    if starting_capital_inr is not None and starting_capital_inr < 0:
        errors.append("starting_capital_inr cannot be negative.")
        starting_capital_inr = 0.0
    if starting_capital_inr is not None and starting_capital_inr == 0:
        errors.append("starting_capital_inr must be positive.")

    if target_capital_usd is None:
        errors.append("target_capital_usd is None.")
        target_capital_usd = 0.0
    if target_capital_usd is not None and target_capital_usd <= 0:
        errors.append("target_capital_usd must be positive when provided.")
        target_capital_usd = 0.0

    if n_days is not None and n_days <= 0:
        errors.append("n_days must be positive.")
        n_days = 10

    if n_trades is not None and n_trades < 0:
        errors.append("n_trades must be positive when provided.")
        n_trades = 0

    if inr_per_usd is None:
        errors.append("inr_per_usd is required (FX_RATE_UNAVAILABLE).")
    elif inr_per_usd <= 0:
        errors.append("inr_per_usd must be positive.")
        inr_per_usd = DEFAULT_PLACEHOLDER_INR_PER_USD

    starting_capital_usd = compute_starting_capital_usd(starting_capital_inr, inr_per_usd if inr_per_usd else DEFAULT_PLACEHOLDER_INR_PER_USD)

    if len(errors) > 0:
        return {"status": "ERROR", "errors": errors, "starting_capital_inr": starting_capital_inr, "starting_capital_usd": starting_capital_usd, "target_capital_usd": target_capital_usd, "n_days": n_days, "inr_per_usd": inr_per_usd}

    daily_return = compute_required_daily_return(starting_capital_usd, target_capital_usd, n_days or 10)
    total_return_pct = compute_required_total_return(starting_capital_usd, target_capital_usd)
    daily_return_pct = daily_return * 100.0

    if n_trades and n_trades > 0:
        per_trade_return = compute_required_per_trade_return(starting_capital_usd, target_capital_usd, n_trades)
        per_trade_return_pct = per_trade_return * 100.0
    else:
        per_trade_return = daily_return
        per_trade_return_pct = daily_return_pct
        warnings.append("n_trades not specified; using daily compounding fallback.")

    hourly_return = compute_hourly_return_from_daily(daily_return)

    estimated_fees_usd = compute_fees_estimate(n_trades or 10, fee_per_trade_bps=10.0)
    estimated_slippage_usd = compute_slippage_estimate(n_trades or 10, slippage_per_trade_bps=4.0)
    estimated_funding_usd = compute_funding_estimate(n_days or 10, funding_bps_per_day=1.0)
    estimated_market_impact_usd = compute_market_impact_estimate(n_trades or 10, impact_per_trade_bps=0.5)

    fees_pct = (estimated_fees_usd / target_capital_usd) * 100.0 if target_capital_usd > 0 else 0.0
    slippage_pct = (estimated_slippage_usd / target_capital_usd) * 100.0 if target_capital_usd > 0 else 0.0
    funding_pct = (estimated_funding_usd / target_capital_usd) * 100.0 if target_capital_usd > 0 else 0.0
    market_impact_pct = (estimated_market_impact_usd / target_capital_usd) * 100.0 if target_capital_usd > 0 else 0.0

    net_return_pct = compute_net_required_return_after_costs(daily_return_pct, fees_pct, slippage_pct, funding_pct, market_impact_pct)

    notes: List[str] = warnings + [
        f"Starting INR: {starting_capital_inr}",
        f"Starting USD: {starting_capital_usd:.6f}",
        f"Target USD: {target_capital_usd:.2f}",
        f"Total multiple: {(target_capital_usd / starting_capital_usd):.4f}",
        f"Required daily return: {daily_return:.6f} ({daily_return_pct:.4f}%)",
        f"Required per-trade return: {per_trade_return:.6f} ({per_trade_return_pct:.4f}%)",
        f"Estimated fees: {estimated_fees_usd:.4f} USD ({fees_pct:.4f}%)",
        f"Estimated slippage: {estimated_slippage_usd:.4f} USD ({slippage_pct:.4f}%)",
        f"Estimated funding: {estimated_funding_usd:.4f} USD ({funding_pct:.4f}%)",
        f"Estimated market impact: {estimated_market_impact_usd:.4f} USD ({market_impact_pct:.4f}%)",
        f"Net required return after costs: {net_return_pct:.4f}%",
    ]

    return {
        "status": "OK",
        "starting_capital_inr": starting_capital_inr,
        "starting_capital_usd": starting_capital_usd,
        "target_capital_usd": target_capital_usd,
        "n_days": n_days or 10,
        "inr_per_usd": inr_per_usd or DEFAULT_PLACEHOLDER_INR_PER_USD,
        "required_daily_return": daily_return,
        "required_daily_return_pct": daily_return_pct,
        "required_per_trade_return": per_trade_return,
        "required_per_trade_return_pct": per_trade_return_pct,
        "required_hourly_return": hourly_return,
        "estimated_fees_usd": estimated_fees_usd,
        "estimated_slippage_usd": estimated_slippage_usd,
        "estimated_funding_usd": estimated_funding_usd,
        "estimated_market_impact_usd": estimated_market_impact_usd,
      
        "net_required_return_pct": net_return_pct,
        "calculation_notes": notes,
    }


def test_zero_capital():
    return validate_required_return(starting_capital_inr=0, target_capital_usd=1000000, n_days=10)

def test_negative_capital():
    return validate_required_return(starting_capital_inr=-100, target_capital_usd=1000000, n_days=10)

def test_zero_target():
    return validate_required_return(starting_capital_inr=1000, target_capital_usd=0, n_days=10)

def test_invalid_duration():
    return validate_required_return(starting_capital_inr=1000, target_capital_usd=1000000, n_days=0)

def test_invalid_trade_count():
    return validate_required_return(starting_capital_inr=1000, target_capital_usd=1000000, n_trades=-5)

def test_missing_fx_rate():
    return validate_required_return(starting_capital_inr=1000, target_capital_usd=1000000, n_days=10, inr_per_usd=None)

def test_extremely_large_target():
    return validate_required_return(starting_capital_inr=1000, target_capital_usd=1000000000, n_days=10)

def test_floating_point_precision():
    return validate_required_return(starting_capital_inr=1000, target_capital_usd=1000000, n_days=10)

def test_fee_slippage_calculations():
    result = validate_required_return(starting_capital_inr=1000, target_capital_usd=10000, n_days=10, n_trades=100)
    fees = result.get("estimated_fees_usd", 0)
    slippage = result.get("estimated_slippage_usd", 0)
    return {"status": "OK", "estimated_fees_usd": fees, "estimated_slippage_usd": slippage}
