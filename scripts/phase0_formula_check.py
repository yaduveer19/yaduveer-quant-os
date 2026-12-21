"""Phase 0 verification of the numerical examples in QUANT_FORMULA_CATALOG.md.

Run:  python scripts/phase0_formula_check.py
No third-party packages are required. Exit code 0 means all checks passed.
"""
import math
import random

FAILS = []


def check(name, got, expected, tol=1e-3):
    ok = abs(got - expected) <= tol
    print(f"{'PASS' if ok else 'FAIL'}  {name:<34} got={got:.6f}  expected={expected:.6f}")
    if not ok:
        FAILS.append(name)


def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_pdf(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


print("== Core metric examples ==")
# 1. Spread / mid / microprice -------------------------------------------------
bid, ask = 100.00, 100.10
q_bid, q_ask = 2.0, 1.0
spread = ask - bid
mid = (ask + bid) / 2
micro = (ask * q_bid + bid * q_ask) / (q_bid + q_ask)
check("spread", spread, 0.10, 1e-9)
check("mid", mid, 100.05, 1e-9)
check("microprice", micro, 100.066667, 1e-5)

# 2. Order book imbalance ------------------------------------------------------
B, A = 120.0, 80.0
check("OBI", (B - A) / (B + A), 0.20, 1e-9)

# 3. Order Flow Imbalance (Cont-Kukanov-Stoikov, one step) ---------------------
pb0, qb0, pa0, qa0 = 100.00, 5.0, 100.10, 4.0
pb1, qb1, pa1, qa1 = 100.05, 6.0, 100.10, 3.0
e_bid = (qb1 if pb1 >= pb0 else 0.0) - (qb0 if pb1 <= pb0 else 0.0)
e_ask = -(qa1 if pa1 <= pa0 else 0.0) + (qa0 if pa1 >= pa0 else 0.0)
check("OFI single step", e_bid + e_ask, 7.0, 1e-9)

# 4. Cumulative Volume Delta ---------------------------------------------------
check("CVD", sum([3.0, -1.5, 2.0]), 3.5, 1e-9)

# 5. VWAP ----------------------------------------------------------------------
px, vol = [100.0, 101.0, 99.0], [2.0, 3.0, 1.0]
check("VWAP", sum(p * v for p, v in zip(px, vol)) / sum(vol), 100.333333, 1e-5)

# 6. Realized volatility (close-to-close, sum of squared log returns) ----------
prices = [100.0, 101.0, 100.5, 102.0]
log_rets = [math.log(prices[i] / prices[i - 1]) for i in range(1, len(prices))]
rv = math.sqrt(sum(r * r for r in log_rets))
check("RV (3 intervals)", rv, 0.018524, 1e-5)

# 7. Parkinson / Garman-Klass (single bar example) -----------------------------
hi, lo, op, cl = 102.0, 98.0, 100.0, 101.0
park = math.sqrt(math.log(hi / lo) ** 2 / (4.0 * math.log(2.0)))
gk = math.sqrt(0.5 * math.log(hi / lo) ** 2 - (2.0 * math.log(2.0) - 1.0) * math.log(cl / op) ** 2)
check("Parkinson (1 bar)", park, 0.024026, 1e-5)
check("Garman-Klass (1 bar)", gk, 0.027604, 1e-5)

# 8. Dollar GEX per 1% move ----------------------------------------------------
S, gamma, oi, mult, s = 60000.0, 0.0004, 1000.0, 1.0, 1.0
gex = 0.01 * S * S * (s * gamma * oi * mult)
check("GEX per 1% (USD)", gex, 14_400_000.0, 1e-6)

# 9. Perp basis (annualized) ---------------------------------------------------
fut, spot, days = 61_200.0, 60_000.0, 30.0
basis_ann = ((fut - spot) / spot) * (365.0 / days)
check("Perp basis annualized", basis_ann, 0.243333, 1e-5)

# 10. Black-Scholes call, put and greeks ---------------------------------------
S0, K, T, r, sig = 60000.0, 60000.0, 30.0 / 365.0, 0.05, 0.60
d1 = (math.log(S0 / K) + (r + 0.5 * sig * sig) * T) / (sig * math.sqrt(T))
d2 = d1 - sig * math.sqrt(T)
call = S0 * norm_cdf(d1) - K * math.exp(-r * T) * norm_cdf(d2)
put = K * math.exp(-r * T) * norm_cdf(-d2) - S0 * norm_cdf(-d1)
delta_c = norm_cdf(d1)
gamma_bs = norm_pdf(d1) / (S0 * sig * math.sqrt(T))
vega = S0 * norm_pdf(d1) * math.sqrt(T)
theta_c = -(S0 * norm_pdf(d1) * sig) / (2 * math.sqrt(T)) - r * K * math.exp(-r * T) * norm_cdf(d2)
rho_c = K * T * math.exp(-r * T) * norm_cdf(d2)
check("BS call", call, 4228.13, 0.05)
check("BS put", put, 3982.07, 0.05)
check("BS delta (call)", delta_c, 0.543755, 1e-5)
check("BS vega (per 1.00 vol)", vega, 6821.08, 0.5)
check("BS theta (per year)", theta_c, -26316.79, 1.0)
check("BS rho (per 1.00 rate)", rho_c, 2334.01, 1.0)
print(f"      [info] BS gamma={gamma_bs:.8f}, theta/day={theta_c/365:.2f}, vega/1%={vega/100:.2f}, rho/1%={rho_c/100:.2f}")

# 11. Expectancy ---------------------------------------------------------------
p, W, L, C = 0.55, 40.0, 20.0, 5.0
check("Expectancy", p * W - (1 - p) * L - C, 8.0, 1e-9)

# 12. Kelly fraction -----------------------------------------------------------
b = W / L
kelly = p - (1 - p) / b
check("Full Kelly fraction", kelly, 0.325, 1e-9)
check("Quarter Kelly fraction", kelly / 4, 0.08125, 1e-9)

# 13. Risk of ruin (unit random walk, p>0.5) -----------------------------------
rr = ((1 - p) / p) ** 10
check("Risk of ruin (u=10 units)", rr, 0.134431, 1e-5)

# 14. Challenge compounding math ----------------------------------------------
inr_usd = 90.0
start_usd = 1000.0 / inr_usd
multiple = 1_000_000.0 / start_usd
per_trade = multiple ** (1.0 / 100.0) - 1.0
print(f"      [info] start_usd={start_usd:.4f}, multiple={multiple:.1f}x, per_trade={per_trade*100:.4f}%")
check("Challenge multiple (x)", multiple, 90000.0, 1.0)
check("Required net growth/trade %", per_trade * 100, 12.0837, 0.0001)
c = 0.001  # 10 bps round-trip cost
check("Gross growth/trade @10bps cost %", ((1 + per_trade) / (1 - c) - 1) * 100, 12.1959, 0.0001)

# 15. Max drawdown -------------------------------------------------------------
eq = [100.0, 110.0, 105.0, 120.0, 96.0, 130.0]
peak, mdd = eq[0], 0.0
for v in eq:
    peak = max(peak, v)
    mdd = max(mdd, (peak - v) / peak)
check("Max drawdown", mdd, 0.20, 1e-9)

# 16. Monte Carlo of 100-trade challenge (fixed seed, deterministic) -----------
random.seed(42)
WIN, LOSS, N, SIMS = 0.1209, 0.02, 100, 5000
hits, ruins = 0, 0
for _ in range(SIMS):
    e = 1.0
    for _t in range(N):
        r = random.random()
        if r < 0.75:
            e *= (1 + WIN)
        else:
            e *= (1 - LOSS)
        if e < 0.01:
            break
    if e >= 90000.0:
        hits += 1
    if e < 0.01:
        ruins += 1
print(f"      [info] MC p_win=0.75, W=12.09%, L=2%: reach 90000x={hits/SIMS*100:.2f}% ruin={ruins/SIMS*100:.2f}%")

# 17. Timestamp alignment sanity (receive time ordering) ----------------------
t_ex, t_rx = 1_797_750_000_123, 1_797_750_000_197
check("Feed latency (ms)", float(t_rx - t_ex), 74.0, 1e-9)

# 18. Challenge honesty tables -------------------------------------------------
print()
print("== Required net average win per trade to reach 12.0837%/trade (avg loss = 2%) ==")
g_req = math.log(1 + per_trade)
for p_win in (0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95):
    need = math.exp((g_req + (1 - p_win) * math.log(1 / 0.98)) / p_win) - 1
    print(f"      win_rate={p_win:.2f}  required_avg_win={need*100:.2f}%")

print()
print("== 1% equity risk per trade: expected log-growth per trade and trades to 90000x ==")
ln_goal = math.log(90000.0)
print("      p_win |   RR=1:1           1:2             1:3             1:4")
for p_win in (0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95):
    row = f"      {p_win:.2f}  |"
    for rr_b in (1, 2, 3, 4):
        w, l = 0.01 * rr_b, 0.01
        g = p_win * math.log(1 + w) + (1 - p_win) * math.log(1 - l)
        if g <= 0:
            row += "   no-growth         "
        else:
            n = ln_goal / g
            row += f"  {g*100:5.2f}%/t {n:5.0f}t  "
    print(row)

print()
if FAILS:
    print("FAILED:", FAILS)
    raise SystemExit(1)
print("All Phase 0 formula example checks passed.")
