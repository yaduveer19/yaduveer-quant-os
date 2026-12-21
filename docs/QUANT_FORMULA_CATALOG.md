# QUANT FORMULA CATALOG

Version: 1.0 (Phase 0). Every numeric example below was computed and asserted by
`scripts/phase0_formula_check.py` on 2026-12-21 (exit code 0, 28 checks).

This catalog is the single source of truth for metric definitions. A formula is not
implemented until it has: an ID, units, input fields, source, sampling frequency,
edge cases, missing-data behavior, a confidence/quality rule, a reference
implementation and unit tests. A formula is never treated as a proven trading signal.

## 0. Conventions

- **Price** in quote currency per 1 base unit unless the instrument is inverse or an
  option premium (then premium currency per contract as declared in L0 metadata).
- **Size** in base units after adapter normalization; raw exchange units (contracts)
  are kept in the raw payload. Inverse contracts: convert contract count to base
  quantity with the contract multiplier before computing volume metrics, and store
  the multiplier used.
- **Timestamps** in UTC epoch milliseconds. Exchange time and receive time are separate.
- **Missing data**: return `None`/`NaN` with a quality flag. Never forward-fill prices
  or sizes silently. Metrics depending on missing inputs return `None`, not 0.
- **Division by zero** or empty windows: return `None` (`null`), never 0 or infinity.
- **Confidence**: every feature carries `quality.status` and `confidence` in [0,1];
  inputs older than `stale_after_ms` reduce confidence to 0 and set `STALE`.
- **Signed conventions**: buy aggressor volume positive, sell negative; bid-side
  imbalance positive when bids dominate. Sign conventions are fixed here and tested.

Catalog IDs:

| Range | Area |
|---|---|
| QF-001..019 | Market microstructure and order flow |
| QF-020..029 | Volume and auction-market analytics |
| QF-030..039 | Volatility |
| QF-040..049 | Derivatives and options |
| QF-050..059 | Statistics, time series, advanced models |
| QF-060..069 | Portfolio, risk and challenge math |
| QF-070..079 | Execution cost and market impact |

---

## 1. Market microstructure and order flow

### QF-001 Spread
- **Formula**: `spread = best_ask - best_bid`; relative spread `= spread / mid`.
- **Variables**: `best_bid`, `best_ask` (prices); `mid` (QF-003).
- **Units**: quote currency; relative in bps (`* 10000`).
- **Inputs/source**: L1 BBO event (`BBO`). **Frequency**: per BBO update.
- **Assumptions/limits**: invalid if bid >= ask (crossed book -> quality flag `CROSSED`).
- **Missing data**: if either side is empty -> `None`.
- **Example**: ask 100.10, bid 100.00 -> spread = 0.10; mid = 100.05 -> relative = 9.995 bps.
- **Reference**: `ask - bid`.
- **Tests**: crossed book; zero spread; one-sided book.

### QF-002 Mid-price
- **Formula**: `mid = (best_ask + best_bid) / 2`.
- **Units**: quote currency. **Inputs**: `BBO`. **Frequency**: per BBO update.
- **Example**: (100.10 + 100.00) / 2 = 100.05.

### QF-003 Microprice (size-weighted mid)
- **Formula**: `MP = (P_a * Q_b + P_b * Q_a) / (Q_b + Q_a)`.
- **Variables**: `P_a, P_b` best ask/bid prices; `Q_a, Q_b` their sizes.
- **Units**: quote currency. **Inputs**: `BBO`. **Frequency**: per BBO update.
- **Interpretation**: weights the ask by bid size, because heavy bid size makes an
  upward tick more likely. Microprice deviation `= MP - mid`.
- **Edge cases**: `Q_b + Q_a == 0` -> `None`; crossed book -> `None`.
- **Example**: Pa=100.10, Pb=100.00, Qb=2.0, Qa=1.0 -> (200.20 + 100.00)/3 = **100.066667**.
- **Python reference**:
```python
def microprice(best_bid, bid_qty, best_ask, ask_qty):
    if bid_qty <= 0 or ask_qty <= 0 or best_ask <= best_bid:
        return None
    return (best_ask * bid_qty + best_bid * ask_qty) / (bid_qty + ask_qty)
```
- **Tests**: above example; zero qty; crossed book.

### QF-004 Order Book Imbalance (OBI)
- **Formula**: `OBI = (B - A) / (B + A)`, depth up to chosen level `k` (e.g. top 5/10/20).
- **Variables**: `B` = sum of bid sizes in levels `1..k`; `A` = sum of ask sizes.
- **Units**: dimensionless, range [-1, +1]. **Inputs**: L2 book.
- **Frequency**: per book update; sampled at feature cadence.
- **Limits**: sensitive to spoofing/pull-refresh; normalize depth level across venues.
- **Example**: B=120, A=80 -> **+0.20**.
- **Python reference**:
```python
def order_book_imbalance(bid_depth, ask_depth):
    total = bid_depth + ask_depth
    return None if total <= 0 else (bid_depth - ask_depth) / total
```
- **Tests**: balanced (0), one-sided (+/-1), empty (None).

### QF-005 Order Flow Imbalance (OFI)
- **Formula** (Cont, Kukanov, Stoikov 2014, one update step):
  `OFI_n = e_bid_n + e_ask_n` where
  `e_bid_n = I(Pb_n >= Pb_{n-1}) * qb_n - I(Pb_n <= Pb_{n-1}) * qb_{n-1}`,
  `e_ask_n = I(Pa_n <= Pa_{n-1}) * qa_{n-1} - I(Pa_n >= Pa_{n-1}) * qa_n`.
  Cumulative OFI is a rolling sum over the window.
- **Variables**: `Pb, Pa` best bid/ask; `qb, qa` their sizes; `I(.)` = 1 if true else 0.
- **Units**: base units (size). **Inputs**: consecutive L1 snapshots. **Frequency**: per BBO update.
- **Assumptions**: best-level only in this form; multi-level OFI is a separate extension.
- **Example**: bid 100.00 x 5 -> 100.05 x 6; ask 100.10 x 4 -> 100.10 x 3.
  `e_bid = 6 - 0 = +6` (price rose), `e_ask = 4 - 3 = +1` (price flat, size dropped) -> **OFI = +7**.
- **Python reference**:
```python
def ofi_step(pb0, qb0, pa0, qa0, pb1, qb1, pa1, qa1):
    e_bid = (qb1 if pb1 >= pb0 else 0.0) - (qb0 if pb1 <= pb0 else 0.0)
    e_ask = (qa0 if pa1 >= pa0 else 0.0) - (qa1 if pa1 <= pa0 else 0.0)
    return e_bid + e_ask
```
- **Tests**: the example; bid down size up; ask up size unchanged.

### QF-006 Queue imbalance
- **Formula**: `QI = Q_b / (Q_b + Q_a) - 0.5` (range [-0.5, +0.5]) or ratio `Q_b / (Q_b + Q_a)`.
- **Units**: dimensionless. **Inputs**: L1. **Limits**: top-of-book only.
- **Example**: Qb=2.0, Qa=1.0 -> ratio 0.6667, `QI = +0.1667`.

### QF-007 Depth imbalance at level k and cumulative depth
- **Formula**: `DI_k = (Σ_{i=1..k} B_i - Σ_{i=1..k} A_i) / (Σ B_i + Σ A_i)`.
  Cumulative depth `CD^bid_k = Σ_{i=1..k} B_i`.
- **Units**: base units / dimensionless. **Inputs**: L2 book up to depth k.
- **Example**: bids [2,5], asks [1,4] -> DI_2 = (7-5)/12 = +0.1667.

### QF-008 Book slope / liquidity concentration
- **Formula**: slope on each side = `(mean_size_per_level) / (price_distance_from_mid)` or
  regression of cumulative size on price distance; concentration = share of total depth
  within x bps of mid.
- **Units**: size per price unit / fraction. **Inputs**: L2. **Limits**: depends on
  venue price grid; compare only within the same instrument.
- **Example**: 80% of top-10 depth within 5 bps -> concentration 0.80.
- **Note**: implementation details fixed in Phase 6 with venue-specific tick handling.

### QF-009 Trade aggressor classification
- **Rule 1 (preferred)**: use the exchange flag (`aggressor` in `TRADE`), `source=exchange_flag`.
- **Rule 2 (Lee-Ready fallback)**: compare trade price to prevailing mid:
  above mid -> BUY, below mid -> SELL, at mid -> tick test (direction of last price
  change; if none -> previous classified side; if none -> `unknown`).
- **Output**: side + `aggressor_source` + confidence (1.0 exchange flag, 0.8 quote rule,
  0.5 tick test, 0.0 unknown).
- **Limits**: the fallback can misclassify large trades that walk the book; trades
  marked `unknown` are excluded from delta and counted separately.

### QF-010 Volume delta and Cumulative Volume Delta (CVD)
- **Formula**: per bucket `Delta_t = V_buy,t - V_sell,t`;
  `CVD_t = Σ_{i=1..t} (V_buy,i - V_sell,i)`.
- **Variables**: `V_buy`, `V_sell` = base volume classified by QF-009.
- **Units**: base units (or USD quote volume for USD-CVD; declare which).
- **Inputs**: `TRADE` stream. **Frequency**: per trade, aggregated per candle.
- **Limits**: depends on aggressor accuracy; divergences are signals only with context.
- **Example**: trades +3.0, -1.5, +2.0 -> Delta = +3.5, CVD from 0 = **+3.5**.
- **Python reference**:
```python
def cvd(signed_volumes):
    total = 0.0
    for v in signed_volumes:
        total += v
    return total
```
- **Tests**: all buys, all sells, unknown-side exclusion, empty -> 0.

### QF-011 Delta divergence
- **Formula**: `divergence = sign(Δprice) * sign(ΔCVD)` differs within window where
  price makes a new high (low) but CVD does not (bearish/bullish divergence).
- **Output**: `NONE`, `BULLISH`, `BEARISH` + magnitude = normalized gap between price
  change and CVD slope. **Limits**: descriptive pattern, not a probability.

### QF-012 VPIN (trade-flow toxicity)
- **Formula**: split trades into equal-volume buckets `V`; bucket imbalance
  `|V_buy - V_sell|`; `VPIN = Σ_{j=1..n} |V_buy,j - V_sell,j| / (n * V)`.
- **Units**: dimensionless [0,1]. **Inputs**: classified trades. **Frequency**: per bucket.
- **Limits**: depends on aggressor classification; bucket size choice matters.
- **Example**: two buckets of V=10: (+8,-2) and (+3,-7) -> (6+4)/(2*10) = **0.50**.

### QF-013 Trade intensity
- **Formula**: `TI = N_trades / window_seconds` and `volume_intensity = volume / window_seconds`;
  z-score vs rolling baseline (QF-050).
- **Units**: trades/s, base/s. **Inputs**: trades. **Example**: 30 trades in 10 s -> 3 trades/s.

### QF-014 Absorption estimate (model)
- **Formula** (version `abs-v1`): over window `w`, on the bid side
  `Abs_bid = sell_volume_executed_at_bid / max(1, |mid_end - mid_start| / tick_size)`.
  Normalize by rolling median. High `Abs_bid` with flat/rising price = passive bid
  absorption; symmetric for asks.
- **Units**: base units per tick (normalized score). **Inputs**: trades + BBO + tick size.
- **Limits**: heuristic; large prints can be spoofed or hedged elsewhere. Always report
  window, tick size and normalization. **Tests**: flat price with heavy sell flow gives a
  higher score than falling price with the same flow.

### QF-015 Liquidity replenishment and probabilistic iceberg score
- **Formula**: per price level, `R = replenished_qty / consumed_qty` over window; count
  refresh events after trades at that level. `IcebergScore = w1 * min(R, R_cap) + w2 * refresh_count_norm`,
  weights fixed and versioned; output in [0,1].
- **Limits**: **estimates hidden liquidity probability; never claims to know hidden
  orders.** Can be wrong if market makers simply re-quote. Requires L2 level history.

### QF-016 Sweep detection
- **Formula**: a sweep = `k >= 2` consecutive same-side aggressive trades within `T` ms
  that consume `>= L` distinct price levels. Output event with start/end, levels consumed,
  total volume and price move.
- **Units**: count, base units, ticks. **Inputs**: trades + book. **Tests**: synthetic
  3-level buy sweep detected; single large trade at one level is not a sweep.

### QF-017 Large trade detection
- **Formula**: trade size `>= z * rolling_std` or `>= q_p` quantile of trailing `W`
  trades (e.g. 99th percentile), with minimum absolute size filter. Output side, size,
  percentile. **Limits**: thresholds are regime-dependent.

### QF-018 Trade clustering
- **Formula**: group trades into clusters when inter-arrival `< δ` ms and same side;
  output cluster size, duration, price range.
- **Limits**: δ must be chosen per instrument liquidity.

### QF-019 Weighted mid-price (alternative)
- **Formula**: `WMP = (P_b * w_a + P_a * w_b) / (w_a + w_b)` with `w` = sizes or
  exponentially decayed sizes. Microprice (QF-003) is the special case with raw sizes.
  Record which weighting is used.

---

## 2. Volume and auction-market analytics

### QF-020 VWAP
- **Formula**: `VWAP = Σ_i (P_i * V_i) / Σ_i V_i`.
- **Units**: quote currency. **Inputs**: trades (or candles with volume). **Frequency**: per trade/candle; session reset optional.
- **Limits**: choice of trade price vs candle typical price must be fixed; use trade prints where possible.
- **Example**: (100*2 + 101*3 + 99*1) / 6 = **100.333333**.
- **Python reference**:
```python
def vwap(prices, volumes):
    tv = sum(volumes)
    if tv <= 0:
        return None
    return sum(p * v for p, v in zip(prices, volumes)) / tv
```
- **Tests**: simple example; zero total volume -> None.

### QF-021 Anchored VWAP (AVWAP)
- **Formula**: VWAP from anchor event (session open, swing high/low, news time, large trade),
  `AVWAP_t = Σ_{i=anchor..t} P_i V_i / Σ V_i`.
- **Inputs**: trades + anchor timestamp or event. **Frequency**: per trade/candle.
- **Limits**: anchor choice is subjective; store the anchor reason and timestamp.

### QF-022 Session Volume Profile
- **Formula**: assign each trade (or candle at typical price weighted by volume) to price
  bins of `tick_size * k`; `vol(b) += V_i`. Session resets at configurable boundary.
- **Output**: histogram by price bin. **Units**: base volume per bin.

### QF-023 Fixed Range Volume Profile (FRVP)
- Same as QF-022 over an explicit `[start_ts, end_ts]` or price range.

### QF-024 POC (Point of Control)
- **Formula**: `POC = argmax_b vol(b)` (tie -> lowest price bin; tie rule fixed).
- **Units**: price. **Limits**: depends on bin size and range choice.

### QF-025 Value Area High/Low (VAH/VAL)
- **Algorithm**: start with POC bin; repeatedly add the adjacent bin (above or below)
  with the larger volume until included volume >= 70% of total; VAH = upper edge of the
  highest included bin, VAL = lower edge of the lowest included bin.
- **Limits**: standard 70% is a convention, not a law; report the percentage used.

### QF-026 HVN / LVN
- **Formula**: local volume maxima (HVN) and minima (LVN) in the profile using a
  lookaround of `m` bins and a threshold fraction of mean volume.

### QF-027 Volume delta profile
- **Formula**: per price bin, `Σ V_buy - Σ V_sell`. Used for footprint and delta divergence.
- **Units**: base volume per price bin.

### QF-028 Footprint candle
- **Formula**: for each candle (time x price bin): bid volume (aggressive sells) and ask
  volume (aggressive buys), total volume, delta = ask - bid.
- **Inputs**: classified trades. **Limits**: inherits aggressor classification quality.

### QF-029 Volume-weighted liquidity zones
- **Formula**: bins where traded volume and resting depth both exceed thresholds;
  score = normalized(volume) * normalized(depth). **Limits**: model, not a guarantee of
  future support/resistance.

---

## 3. Volatility

### QF-030 Realized volatility (close-to-close)
- **Formula**: `r_i = ln(P_i / P_{i-1})`; `RV = sqrt(Σ_{i=1..n} r_i^2)` over the window
  (raw, non-annualized). Annualized: `RV_ann = RV * sqrt(periods_per_year)`.
- **Units**: dimensionless (log-return standard deviation). **Inputs**: trade/candle closes.
- **Frequency**: per window (e.g. 1m, 5m, 1h, 1d).
- **Limits**: no drift term; sensitive to sampling frequency and microstructure noise
  at very fine sampling; zero returns under-state volatility.
- **Example**: prices 100, 101, 100.5, 102 -> log returns 0.009950, -0.004963, 0.014815
  -> **RV = 0.018524** (3 intervals).
- **Python reference**:
```python
import math
def realized_vol(prices):
    rets = [math.log(prices[i] / prices[i - 1]) for i in range(1, len(prices))]
    return math.sqrt(sum(r * r for r in rets)) if rets else None
```
- **Tests**: example; constant price -> 0; single price -> None.

### QF-031 Parkinson volatility
- **Formula**: `σ² = (1 / (4 ln 2)) * (1/n) Σ ln(H_i / L_i)²`; `σ = sqrt(σ²)`.
- **Inputs**: OHLC highs/lows. **Limits**: ignores gaps and drift; uses only range.
- **Example** (1 bar, H=102, L=98): ln(102/98)² = 0.0016004 -> σ² = 0.0005772 -> **σ = 0.024026**.

### QF-032 Garman-Klass volatility
- **Formula**: `σ² = (1/n) Σ [0.5 ln(H_i/L_i)² - (2 ln 2 - 1) ln(C_i/O_i)²]`; `σ = sqrt(σ²)`.
- **Inputs**: OHLC. **Limits**: assumes no overnight jumps (24/7 crypto reduces this concern).
- **Example** (O=100, H=102, L=98, C=101): **σ = 0.027604**.

### QF-033 Yang-Zhang volatility
- **Formula**: `σ² = σ_O² + k σ_C² + (1 - k) σ_RS²`, where `σ_O²` = sample variance of
  overnight (previous close -> open) log returns, `σ_C²` = sample variance of open-to-close
  log returns, `σ_RS²` = mean Parkinson variance per bar, `k = 0.34 / (1.34 + (n+1)/(n-1))`.
- **Limits**: needs open/close gaps; for 24/7 crypto the overnight component is small.
- **Tests**: equals GK/Parkinson when gaps are zero (approx) and k-weights verified.

### QF-034 EWMA volatility
- **Formula**: `σ_t² = λ σ_{t-1}² + (1 - λ) r_t²`; `σ_t = sqrt(σ_t²)`.
  `λ` from span `N`: `λ = (N - 1)/(N + 1)` (e.g. span 20 -> 0.9048; span 60 -> 0.9672).
- **Inputs**: return series. **Initialization**: `σ_0²` = sample variance of first `N` returns.

### QF-035 GARCH(1,1) (research, Phase 9)
- **Formula**: `σ_t² = ω + α r_{t-1}² + β σ_{t-1}²`, with `ω > 0, α >= 0, β >= 0, α + β < 1`.
- **Limits**: parameters must be fitted per instrument and re-fitted walk-forward; not used as a live tick feature.
- **Reference**: fit via `statsmodels` (to install) or own MLE; tests: simulated GARCH
  series recovers parameters within tolerance; stationarity check.

### QF-036 Volatility regime classification
- **Rule**: compare short-window RV/EWMA against long-window quantiles (e.g. 20th/80th
  percentile of trailing 30 days) -> `LOW`, `NORMAL`, `HIGH`, `EXTREME`; add `CHANGE`
  flag when short/long ratio > threshold. Output regime + confidence + inputs.

---

## 4. Derivatives and options

### QF-040 Perpetual/futures basis
- **Formula**: `basis = (P_perp - P_index) / P_index`; annualized
  `basis_ann = basis * (365 * 24 / hours_to_expiry)` (for perps use a nominal horizon
  such as 1 day and also report the 8h funding-equivalent).
- **Units**: fraction, bps. **Inputs**: `MARK_PRICE`/`INDEX_PRICE` events, or futures vs spot.
- **Example**: perp 61,200 vs index 60,000 over 30 days -> 0.02 -> annualized **0.243333 (24.33%)**.
- **Limits**: perps have no expiry; the "days" factor is a reporting convention. State it.

### QF-041 Funding rate analytics
- **Formula**: `funding_annualized = funding_rate * (24 / interval_hours) * 365`.
  Cumulative funding paid over holding period = `Σ funding_rate_i` at funding timestamps.
- **Units**: fraction per interval; annualized fraction. **Inputs**: `FUNDING` events.
- **Example**: 0.0001 per 8h -> 0.0001 * 3 * 365 = 0.1095 (10.95% annualized).
- **Limits**: predicted funding (where provided) is an estimate; funding changes.

### QF-042 Open interest change
- **Formula**: `OI_change% = (OI_t - OI_{t-k}) / OI_{t-k} * 100`; also absolute change
  and OI z-score. **Units**: percent; contracts or USD (declare). **Inputs**: `OPEN_INTEREST`.
- **Limits**: venues report OI at different frequencies; align timestamps; never mix
  contracts and coin units.

### QF-043 Liquidation pressure
- **Formula**: `LP = (L_long - L_short) / (L_long + L_short)` over window and
  `liq_notional = Σ qty * px`. **Units**: dimensionless; quote currency.
- **Inputs**: `LIQUIDATION` events. **Limits**: only venues with liquidation streams;
  snapshots may be partial; state coverage.

### QF-044 Taker buy/sell ratio and long/short ratio
- **Formula**: `taker_ratio = buy_volume / sell_volume` over window (from exchange
  statistics where provided, else from QF-010). Long/short ratio only where the venue
  publishes it (e.g. Binance top-trader/global account ratios) — copy as observed, do
  not infer.

### QF-045 Black-Scholes reference model
- **Formula**: `d1 = (ln(S/K) + (r + σ²/2) T) / (σ sqrt(T))`, `d2 = d1 - σ sqrt(T)`;
  call `= S N(d1) - K e^{-rT} N(d2)`; put `= K e^{-rT} N(-d2) - S N(-d1)`.
- **Variables**: `S` underlying, `K` strike, `T` years to expiry, `r` risk-free rate, `σ` volatility.
- **Assumptions/limits**: European exercise, no dividends (adjust for crypto options as
  needed), constant vol/rate; crypto markets run 24/7 — define `T` in calendar time.
  Use as a reference model, not truth.
- **Verified example** (S=K=60,000, T=30/365, r=0.05, σ=0.60):
  call **4228.13**, put **3982.07**.

### QF-046 Option Greeks
- **Delta**: call `N(d1)`, put `N(d1) - 1`.
- **Gamma**: `N'(d1) / (S σ sqrt(T))` (same for call/put).
- **Vega**: `S N'(d1) sqrt(T)` (per 1.00 change in σ; divide by 100 for 1 vol point).
- **Theta**: call `-(S N'(d1) σ)/(2 sqrt(T)) - r K e^{-rT} N(d2)` (per year; divide by 365 for per day).
- **Rho**: call `K T e^{-rT} N(d2)` (per 1.00 change in r; divide by 100 for 1%).
- **Verified example output** (same inputs as QF-045): delta 0.543755, gamma 0.00003842,
  vega 6821.08 per 1.00 (68.21 per 1 vol point), theta -26316.79 per year (-72.10 per
  calendar day), rho 2334.01 per 1.00 (23.34 per 1%).
- **Edge cases**: `T -> 0` or `σ -> 0` -> intrinsic value / step greeks; `S, K, T > 0` required.
- **Tests**: put-call parity `C - P = S - K e^{-rT}` within 1e-6; delta in [0,1] for calls.

### QF-047 Implied volatility solver
- **Formula**: find `σ > 0` such that `BS_price(σ) = market_price`.
- **Method**: Newton-Raphson using vega, bracket `[1e-4, 5.0]`; fallback bisection;
  reject prices outside no-arbitrage bounds (`max(S e^{-qT} - K e^{-rT}, 0)` for calls etc.).
- **Output**: IV + solver status + iterations. Never return an IV from stale quotes
  without flagging.
- **Tests**: round-trip: price at σ=0.60 -> solver returns 0.60 within 1e-6; deep OTM
  expensive case; zero vega handled by bisection.

### QF-048 IV rank, percentile, skew, term structure
- **IV rank** `= (IV_t - IV_min_52w) / (IV_max_52w - IV_min_52w) * 100`.
- **IV percentile** = percentage of trailing observations below `IV_t`.
- **Skew** `= IV_25d_put - IV_25d_call` (same expiry), or 25-delta risk reversal.
- **Term structure** `= ATM IV` (nearest strike to forward) by expiry; contango/backwardation
  = sign of `IV(T2) - IV(T1)`.
- **Inputs**: `OPTION_CHAIN_SNAPSHOT` with exchange or solver IV. State which IV source is used.

### QF-049 Gamma Exposure (GEX), gamma flip and max pain
- **Dollar GEX per 1% move**: `GEX = 0.01 * S² * Σ_i (s_i * Γ_i * OI_i * M_i)`.
  - `S` spot (or forward) underlying price; `Γ_i` option gamma (per 1 unit of underlying);
  - `OI_i` open interest in contracts; `M_i` contract multiplier (underlying units per contract);
  - `s_i` modeled dealer position sign: **+1 = assumed dealer long gamma, -1 = assumed dealer short gamma**.
- **Dealer-sign assumption is mandatory and configurable.** Default convention `C1`:
  dealers are assumed long call gamma and short put gamma (`s=+1` calls, `s=-1` puts).
  Alternative `C2`: infer from taker flow — a customer buy of a call is treated as a
  dealer short call position (`s=-1`), a customer sell of a call as dealer long (`s=+1`);
  symmetric for puts. Record the convention, source and timestamp with every GEX value.
  **Open interest alone does not reveal dealer direction.**
- **Units**: quote currency (USD) notional gamma per 1% move. **Inputs**: options chain
  (OI, IV, greeks), spot/index price, contract multiplier.
- **Verified example**: S=60,000, one strike, s=+1, Γ=0.0004, OI=1,000, M=1 ->
  `GEX = 0.01 * 3.6e9 * 0.4 = 14,400,000` USD per 1% move.
- **Gamma flip**: spot level where total GEX crosses zero on a spot grid (bracket and
  linear interpolate; report grid step). **Limits**: model output only; sign convention
  can flip the chart; missing OI/IV data makes it invalid.
- **Max pain**: strike `K* = argmin_K Σ_i payoff_i(K) * OI_i * M_i` at expiry. Descriptive
  statistic only; not a price target.
- **Tests**: single-strike example; sign flip when convention changes; zero OI -> 0.

---

## 5. Statistics, time series and advanced models

### QF-050 Rolling statistics and z-score
- **Formula**: rolling mean/median/std (sample), `z_t = (x_t - mean_w) / std_w` (guard
  `std_w == 0` -> None); robust z-score `= 0.6745 * (x - median) / MAD`.
- **Units**: inherited. **Limits**: window choice; regime shifts break stationarity.

### QF-051 Covariance, correlation, quantiles, bootstrap CI
- **Formulas**: sample covariance/correlation; Pearson and Spearman; empirical quantiles
  with a fixed interpolation rule; bootstrap percentile CI with `B` resamples and fixed RNG seed.
- **Limits**: correlation is not causation; bootstrap assumes approximate stationarity.
- **Tests**: known series correlation = 1/-1/0; bootstrap CI contains point estimate.

### QF-052 Stationarity and autocorrelation
- **Tests**: Augmented Dickey-Fuller (unit root; report statistic, p-value, lags,
  regression type), autocorrelation (ACF), partial autocorrelation (PACF), Ljung-Box.
- **Decision rule**: stationarity is a test result with reported parameters, never a bare boolean.

### QF-053 Cointegration (Engle-Granger, research)
- **Procedure**: OLS `y = α + β x + ε`; ADF on residuals; report β, half-life
  `= ln(0.5) / ln(|ρ|)` from AR(1) residual fit. **Limits**: spurious regression risk
  in small samples; validate out-of-sample.

### QF-054 Kalman filter (local level / state-space)
- **Model**: `x_t = x_{t-1} + w_t`, `w_t ~ N(0, Q)`; observation `z_t = x_t + v_t`,
  `v_t ~ N(0, R)`.
- **Recursion**: predict `x^- = x_{t-1}`, `P^- = P_{t-1} + Q`; gain `K = P^- / (P^- + R)`;
  update `x_t = x^- + K (z_t - x^-)`, `P_t = (1 - K) P^-`.
- **Use**: smoothed microprice/fair value, time-varying hedge ratio (with `Q/R` tuned by MLE).
- **Tests**: constant signal with noise converges; Q=0,R=0 edge; numerically stable update.

### QF-055 Change-point detection (CUSUM)
- **Formula**: `S_t^+ = max(0, S_{t-1}^+ + (x_t - μ_0 - k))`,
  `S_t^- = max(0, S_{t-1}^- - (x_t - μ_0 + k))`; alarm when `S^± > h`.
  `μ_0` baseline mean, `k` allowance (half the shift to detect), `h` threshold.
- **Use**: liquidity regime change, spread regime, feed quality shifts.

### QF-056 Hidden Markov Model (regime, research)
- Two/three-state Gaussian HMM on returns and volatility; fit with Baum-Welch (EM);
  decode with Viterbi; output filtered (causal) state probabilities only — **no
  smoothing with future data in live features**.
- **Tests**: simulated 2-state series recovers states; causality test (no look-ahead).

### QF-057 Hawkes process (event intensity)
- **Formula** (exponential kernel): `λ(t) = μ + Σ_{t_i < t} α e^{-β (t - t_i)}`,
  branching ratio `n = α/β < 1` for stationarity.
- **Use**: trade arrival intensity, liquidation cascades, order-book event bursts.
- **Tests**: simulated events recover `μ, α, β` within tolerance; `α/β >= 1` flagged invalid.

### QF-058 Extreme value theory (tail risk)
- **Method**: peaks-over-threshold with Generalized Pareto Distribution to estimate
  tail VaR/Expected Shortfall; or block maxima GEV. Report threshold and sample size.
- **Limits**: needs enough tail observations; unstable with few extremes.

### QF-059 Bayesian updating (binary evidence)
- **Formula**: Beta-Binomial: prior `Beta(a, b)`, after `s` successes and `f` failures
  posterior `Beta(a+s, b+f)`; posterior mean `(a+s)/(a+b+s+f)`. Use for win-rate
  estimation with honest uncertainty intervals. **Limits**: assumes exchangeable trials;
  regime change breaks it. Report credible interval, not just point estimate.

---

## 6. Portfolio, risk and challenge math

### QF-060 Trade expectancy
- **Formula**: `E = p * W - (1 - p) * L - C`.
- **Variables**: `p` win probability, `W` average win, `L` average loss (positive magnitude),
  `C` all-in cost per trade (fees + slippage + funding impact, in the same unit).
- **Units**: account currency per trade (or return units). **Inputs**: trade ledger including costs.
- **Limits**: `p, W, L` are estimates from a finite sample; use confidence intervals (QF-059).
- **Verified example**: p=0.55, W=40, L=20, C=5 -> 22 - 9 - 5 = **8.0** per trade.
- **Tests**: example; cost that exceeds edge -> negative; p=1 -> W - C.

### QF-061 Kelly fraction and fractional Kelly
- **Formula**: `f* = p - (1 - p) / b`, where `b = W / L` (net odds).
  Fractional Kelly: `f = κ * f*`, `κ in (0, 1]`.
- **Units**: fraction of capital to risk. **Limits**: Kelly assumes known, stable `p` and
  `b`; estimation error over-bets. **This project uses fractional Kelly (κ <= 0.25)
  and never uses Kelly to raise leverage after losses.**
- **Verified example**: p=0.55, W=40, L=20 -> b=2 -> f* = 0.55 - 0.45/2 = **0.325**;
  quarter Kelly = **0.08125**.

### QF-062 Risk of ruin (unit random walk, research table)
- **Formula**: for capital of `u` units, win +1 with prob `p > 0.5`, lose -1 with prob
  `q = 1 - p`, `R = (q / p)^u`; for `p <= 0.5`, ruin probability = 1 in the unlimited-time model.
- **Limits**: idealized; real losses are larger than 1 unit and not i.i.d. Use as a
  warning illustration plus Monte Carlo (QF-064) for realistic cases.
- **Verified example**: p=0.55, q=0.45, u=10 -> **0.134431 (13.44%)**.

### QF-063 Performance ratios
- **Max drawdown**: `MDD = max_t (peak_t - equity_t) / peak_t`.
  Example: equity [100, 110, 105, 120, 96, 130] -> peak 120, trough 96 -> **0.20 (20%)**.
- **Sharpe**: `(mean(r) - rf_period) / std(r) * sqrt(periods_per_year)` (sample std; rf optional).
- **Sortino**: `(mean(r) - target) / downside_deviation * sqrt(periods_per_year)`,
  downside deviation over returns below target.
- **Calmar**: `annualized_return / max_drawdown` (state the annualization method).
- **Tests**: known series; flat equity -> drawdown 0, ratios undefined (None).

### QF-064 Monte Carlo simulation
- **Method**: simulate trade sequences with fixed seed; inputs: win rate distribution
  (or bootstrap from trades), payoff distribution, costs, number of trades, initial
  equity. Outputs: percentiles of final equity, probability of hitting goal, probability
  of ruin (equity below threshold), max drawdown distribution.
- **Verified example** (Phase 0 illustration): 5,000 runs, 100 trades, p=0.75, win
  +12.09%, loss -2%, ruin threshold 1% of start: **0.00% reached 90,000x**, 0.00% ruined.
  This demonstrates that a 75% win rate alone does not reach the challenge target.

### QF-065 Walk-forward validation metrics
- Roll train/validation/test windows; purge overlapping labels and embargo after test
  windows. Report per-fold and pooled out-of-sample metrics: expectancy, net PnL,
  drawdown, Sharpe, Sortino, calibration error (Brier score, reliability curve),
  turnover, cost drag. No repeated tuning on the test set.

### QF-066 Market impact estimate (Kyle's lambda)
- **Formula**: regress signed trade volume on price change: `ΔP_t = λ * q_t + ε`
  (or `|ΔP|` on `|q|` for magnitude); λ is price impact per unit signed volume.
- **Units**: price per base unit. **Use**: execution cost model input, slippage estimate.
- **Limits**: regime-dependent; needs enough trades and clean aggressor signs.

### QF-067 Slippage estimate (walk-the-book)
- **Formula**: for a market order of size Q against L2 book:
  `VWAP_fill = Σ (p_i * q_i) / Q`; `slippage_bps = side * (VWAP_fill - mid) / mid * 10000`
  with `side=+1` buy, `-1` sell. Report also fee_bps and total cost bps.
- **Limits**: does not model queue position or latency; add latency and impact models in
  backtests. **Tests**: order smaller than best size -> slippage = half-spread + fee;
  order walking 2 levels matches hand calculation.

### QF-068 Implementation shortfall
- **Formula**: `IS = side * (exec_avg_px - decision_px) * filled_qty + fees + opportunity_cost_unfilled`.
- **Units**: quote currency. **Use**: execution quality report per order.

### QF-069 Fractional position sizing with cost and liquidation buffer
- **Formula**: risk budget `R_amt = equity * risk_per_trade`; stop distance in price
  `d = |entry - stop|`; raw size `= R_amt / d`; cap by notional limit `<= max_notional`,
  by margin available, and by liquidation-buffer rule: distance from entry to estimated
  liquidation price must be `>= L_min` times `d` (e.g. L_min = 5). Round size DOWN to
  lot size. Final size = min of all caps, and 0 if any required input is missing.
- **Units**: base units. **Limits**: liquidation price formula is venue-specific
  (maintenance margin tiers, fees); use the venue's model plus a safety buffer.
- **Tests**: stop distance larger -> smaller size; cap binding; rounding down; missing
  stop -> 0; buffer violation -> 0.

---

## 7. Challenge compounding math (Phase 16 tracker)

- `multiple = goal_usd / (start_inr / fx_inr_per_usd) = 1,000,000 / 11.1111 = 90,000x`.
- `g_net = multiple^(1/100) - 1 = 0.120837 (12.0837%)`.
- `g_gross = (1 + g_net) / (1 - c) - 1`; with `c = 0.001` -> **12.1959%**.
  With `c = 0.002` -> `(1.120837 / 0.998) - 1 = 12.3081%`.

### 7.1 Required net average win per trade (average loss fixed at 2%)

`p * ln(1 + W) + (1 - p) * ln(0.98) = ln(1.120837)`.

| Win rate | Required net average win |
|---|---|
| 65% | 20.49% |
| 70% | 18.72% |
| 75% | 17.21% |
| 80% | 15.91% |
| 85% | 14.77% |
| 90% | 13.77% |
| 95% | 12.88% |

### 7.2 Expected log-growth at 1% risk per trade, and trades to reach 90,000x

| Win rate | RR 1:1 | RR 1:2 | RR 1:3 | RR 1:4 |
|---|---|---|---|---|
| 65% | 0.30%/t, 3867t | 0.94%/t, 1220t | 1.57%/t, 727t | 2.20%/t, 519t |
| 70% | 0.40%/t, 2888t | 1.08%/t, 1052t | 1.77%/t, 645t | 2.44%/t, 467t |
| 75% | 0.50%/t, 2304t | 1.23%/t, 924t | 1.97%/t, 580t | 2.69%/t, 424t |
| 80% | 0.60%/t, 1917t | 1.38%/t, 825t | 2.16%/t, 527t | 2.94%/t, 388t |
| 85% | 0.70%/t, 1641t | 1.53%/t, 744t | 2.36%/t, 483t | 3.18%/t, 358t |
| 90% | 0.80%/t, 1435t | 1.68%/t, 678t | 2.56%/t, 446t | 3.43%/t, 333t |
| 95% | 0.90%/t, 1275t | 1.83%/t, 623t | 2.76%/t, 414t | 3.68%/t, 310t |

Both tables are outputs of `scripts/phase0_formula_check.py`. They are planning tools.
They do not predict any strategy result.

---

## 8. Definition of done for every metric (Phase 7-9 gate)

1. Catalog entry with ID, version, formula, units, inputs, frequency, assumptions, limits.
2. Reference implementation + Rust implementation (where it runs live).
3. Unit tests: the listed example plus edge cases (empty, zero, stale, crossed, NaN).
4. Property tests for invariants (e.g. OBI in [-1, 1], microprice between best bid and ask,
   probabilities in [0, 1]).
5. Quality/confidence propagation tested.
6. Independent numerical cross-check where an established library exists.

## Phase 4 feature engineering extension
Additional pure, tested formulas live in `python/yq/research/features.py` (`features_v1`,
catalog IDs `FE-001`..`FE-016`): multi-horizon returns, rolling Parkinson/Garman-Klass,
volatility clustering, drawdown/recovery, L2 depth-change/impact/queue-pressure proxies,
trade-flow stats/persistence/divergence, session/rolling/anchored VWAP, extended volume
profile (HHI + TV shift), autocorrelation, Durbin-Levinson PACF, Shannon entropy, skewness,
excess kurtosis, quantiles, MAD robust volatility, Lo-MacKinlay variance ratio, Hurst estimate,
and OU half-life. See `docs/FEATURE_ENGINEERING_CATALOG.md`.
