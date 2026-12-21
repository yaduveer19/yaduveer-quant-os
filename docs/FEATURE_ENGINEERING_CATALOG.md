# FEATURE ENGINEERING CATALOG (Phase 4)

Module: `python/yq/research/features.py` (reusing `yq.quant` and `yq.microstructure`).
Feature version: `features_v1`. Catalog metadata: `yq.research.contracts.FEATURE_CATALOG`.

| ID | Feature | Formula | Units | Window | Complexity | Edge / Missing handling |
|---|---|---|---|---|---|---|
| FE-001 | `simple_returns` | `P_t / P_{t-1} - 1` | fraction | 1 bar | O(n) | `[]` if `<2` bars or non-positive price |
| FE-002 | `log_returns` | `ln(P_t / P_{t-1})` | log-frac | 1 bar | O(n) | `[]` if `<2` bars or non-positive price |
| FE-003 | `multi_horizon_returns` | `P_t / P_{t-h} - 1` | fraction | `h in {1,3,5,10,20,60}` | O(H) | `None` per horizon if insufficient bars |
| FE-004 | `rolling_volatility` | `std(r, ddof=1)` | per-bar frac | 20 | O(w) | `None` if `<window` |
| FE-005 | `realized_volatility` | `sqrt(sum(r_i^2))` | window frac | 20 | O(w) | `None` if `<21` prices |
| FE-006 | `ewma_volatility` | `sqrt(lam*v + (1-lam)*r^2)` | per-bar frac | `lam=0.94` | O(n) | `None` if empty |
| FE-007 | `atr_14` | Wilder EMA(TR, 14) | price | 14 | O(n) | `None` if `<15` bars |
| FE-008 | `rolling_parkinson_vol` | `sqrt(mean(ln(H/L)^2)/(4 ln 2))` | per-bar frac | 20 | O(w) | `None` if `H<L` or `<=0` |
| FE-009 | `rolling_garman_klass_vol` | `sqrt(mean(0.5 ln(H/L)^2 - (2 ln 2 - 1) ln(C/O)^2))` | per-bar frac | 20 | O(w) | `None` if OHLC violates range |
| FE-010 | `volatility_clustering` | `corr(|r_t|, |r_{t-lag}|)` | `[-1,1]` | 40 | O(w) | `None` if constant/short |
| FE-011 | `drawdown_and_recovery` | `(P-peak)/peak`, bars since peak, recovery ratio | frac/bars | full | O(n) | `None` fields if empty |
| FE-012 | `order_book_research_features` | `microstructure_v1` + depth delta, `walk_the_book` impact, L2 queue pressure proxy | mixed | L2 top 20 | O(L) | Explicitly tagged `L2_AGGREGATED`; not L3 queue |
| FE-013 | `trade_flow_research_features` | buy/sell vol, delta, CVD, intensity, size stats, vol accel, delta divergence, flow persistence | base/ratio | window | O(T) | Explicitly tagged `AGG_TRADE_100MS` |
| FE-014 | `vwap_suite` | Session (UTC day), rolling (20), explicit anchored VWAP | price | explicit | O(w) | `None` if no valid volume |
| FE-015 | `volume_profile_extended` | POC, VAH, VAL (70% VA), HHI concentration, TV distribution shift | price/`[0,1]` | 24 bins | O(n+bins) | Tagged `CANDLE_APPROXIMATION` |
| FE-016 | Statistical suite | z-score, corr, cross-corr, autocorr, Durbin-Levinson PACF, Shannon entropy, skew, excess kurtosis, quantiles, `1.4826*MAD`, Lo-MacKinlay VR(5), Hurst est, OU half-life | dimensionless/bars | 20..120 | O(w*lag) | `None` on insufficient/constant series |

All features operate strictly on closed past bars (`candles[:t+1]`) and pass `detect_lookahead_leakage`.
