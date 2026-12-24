# Phase 14.7 — 60-Day Statistical Validation

Generated: `2026-12-24T11:10:29.167635+00:00`
Safety: `LIVE_AUTHORIZED = UNREACHABLE`

Verdict: **NO_PAPER_ELIGIBLE_STRATEGY**

| TF | Exec | Strategy | WF Trades | WF PF | Holdout Trades | Holdout PF | Holdout Net % | CI Low | CI High | Symbols+/6 | Paper Eligible |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1h | maker_touch | `of_volume_profile_auction` | 12 | 1.379 | 10 | 2.292 | 0.2978 | 0.055165 | 2.241301 | 4/6 | False |
| 1h | maker_strict | `of_volume_profile_auction` | 11 | 0.988 | 9 | 2.021 | 0.236 | -0.236365 | 2.142863 | 3/6 | False |
| 1h | taker | `of_volume_profile_auction` | 12 | 1.126 | 10 | 2.07 | 0.256 | -0.108402 | 2.060265 | 3/6 | False |
| 1h | maker_touch | `of_momentum_continuation` | 4 | 2.061 | 2 | 6.195 | 0.0752 | None | None | 1/6 | False |
| 1h | maker_strict | `of_momentum_continuation` | 4 | 2.007 | 2 | 5.525 | 0.0718 | None | None | 1/6 | False |
| 1h | taker | `of_momentum_continuation` | 4 | 1.889 | 2 | 4.225 | 0.0637 | None | None | 1/6 | False |
| 15m | maker_touch | `of_absorption_reversal` | 28 | 0.965 | 12 | 1.287 | 0.182 | -1.494268 | 5.035396 | 1/6 | False |
| 1h | maker_touch | `of_oi_price_interaction` | 105 | 1.559 | 64 | 1.085 | 0.137 | -1.087778 | 1.265627 | 3/6 | False |
| 1h | maker_touch | `of_cvd_price_divergence` | 196 | 0.934 | 113 | 1.039 | 0.1282 | -0.693502 | 0.836411 | 3/6 | False |
| 1h | taker | `of_oi_price_interaction` | 105 | 1.471 | 64 | 1.022 | 0.036 | -1.177712 | 1.157781 | 3/6 | False |
| 1h | maker_strict | `of_cvd_price_divergence` | 189 | 0.836 | 113 | 1.002 | 0.0079 | -0.748204 | 0.771078 | 3/6 | False |
| 15m | taker | `of_absorption_reversal` | 28 | 0.761 | 12 | 0.996 | -0.0026 | -1.643123 | 4.284789 | 1/6 | False |
| 15m | maker_strict | `of_funding_basis_dislocation` | 101 | 0.596 | 79 | 0.994 | -0.0192 | -1.572125 | 1.582699 | 4/6 | False |
| 1h | maker_strict | `of_oi_price_interaction` | 104 | 1.527 | 62 | 0.969 | -0.0508 | -1.314645 | 0.999867 | 3/6 | False |
| 1h | taker | `of_cvd_price_divergence` | 197 | 0.849 | 113 | 0.957 | -0.1473 | -0.820298 | 0.669875 | 3/6 | False |
| 15m | maker_touch | `of_funding_basis_dislocation` | 104 | 0.619 | 81 | 0.958 | -0.1441 | -1.545658 | 1.452145 | 4/6 | False |
| 1h | maker_strict | `of_vwap_mean_reversion` | 25 | 1.4 | 20 | 0.929 | -0.0472 | -1.610764 | 1.533858 | 3/6 | False |
| 1h | maker_touch | `of_vwap_mean_reversion` | 26 | 1.566 | 20 | 0.888 | -0.0745 | -1.619028 | 1.329876 | 2/6 | False |
| 15m | maker_touch | `of_oi_price_interaction` | 295 | 0.91 | 158 | 0.888 | -0.6563 | -0.930288 | 0.409938 | 1/6 | False |
| 1h | maker_strict | `of_mtf_trend_continuation` | 172 | 1.375 | 101 | 0.874 | -0.4436 | -1.110902 | 0.586183 | 2/6 | False |
| 1h | maker_touch | `of_mtf_trend_continuation` | 177 | 1.497 | 102 | 0.873 | -0.4563 | -1.075279 | 0.605472 | 2/6 | False |
| 15m | maker_strict | `of_oi_price_interaction` | 286 | 0.849 | 156 | 0.858 | -0.8185 | -0.997255 | 0.368332 | 1/6 | False |
| 15m | taker | `of_funding_basis_dislocation` | 105 | 0.574 | 81 | 0.876 | -0.4386 | -1.764168 | 1.223547 | 3/6 | False |
| 1h | maker_strict | `of_funding_basis_dislocation` | 40 | 0.807 | 30 | 0.833 | -0.2055 | -1.825004 | 1.440186 | 2/6 | False |
| 1h | maker_touch | `of_funding_basis_dislocation` | 41 | 0.902 | 30 | 0.826 | -0.2133 | -1.845331 | 1.40054 | 2/6 | False |
| 1h | taker | `of_vwap_mean_reversion` | 26 | 1.385 | 20 | 0.824 | -0.1209 | -1.748923 | 1.164865 | 1/6 | False |
| 15m | maker_touch | `of_momentum_continuation` | 148 | 0.758 | 54 | 0.838 | -0.3296 | -1.359998 | 1.122311 | 1/6 | False |
| 15m | maker_touch | `of_mtf_trend_continuation` | 514 | 0.756 | 307 | 0.853 | -1.8933 | -1.029593 | 0.231606 | 1/6 | False |
| 1h | taker | `of_mtf_trend_continuation` | 178 | 1.412 | 102 | 0.825 | -0.6458 | -1.183183 | 0.474373 | 2/6 | False |
| 15m | taker | `of_oi_price_interaction` | 296 | 0.825 | 159 | 0.799 | -1.2191 | -1.139129 | 0.230509 | 1/6 | False |
| 1h | taker | `of_funding_basis_dislocation` | 41 | 0.856 | 30 | 0.776 | -0.2796 | -1.948683 | 1.262931 | 2/6 | False |
| 15m | maker_touch | `of_volatility_breakout` | 122 | 1.213 | 77 | 0.813 | -0.6163 | -1.434768 | 0.172965 | 1/6 | False |
| 15m | maker_strict | `of_mtf_trend_continuation` | 495 | 0.684 | 301 | 0.799 | -2.5913 | -1.111466 | 0.070776 | 1/6 | False |
| 15m | maker_strict | `of_momentum_continuation` | 142 | 0.696 | 51 | 0.768 | -0.4586 | -1.498481 | 0.809993 | 1/6 | False |
| 15m | taker | `of_mtf_trend_continuation` | 517 | 0.681 | 308 | 0.768 | -3.0984 | -1.230632 | 0.006364 | 1/6 | False |
| 15m | taker | `of_momentum_continuation` | 149 | 0.659 | 54 | 0.728 | -0.5784 | -1.612751 | 0.803005 | 1/6 | False |
| 15m | maker_strict | `of_volatility_breakout` | 118 | 1.069 | 76 | 0.75 | -0.8247 | -1.613788 | 0.012583 | 1/6 | False |
| 15m | taker | `of_volatility_breakout` | 122 | 1.091 | 77 | 0.737 | -0.8951 | -1.632483 | -0.06229 | 0/6 | False |
| 15m | maker_touch | `of_vwap_mean_reversion` | 429 | 0.838 | 229 | 0.716 | -2.8981 | -1.388943 | -0.188971 | 1/6 | False |
| 15m | maker_strict | `of_vwap_mean_reversion` | 407 | 0.777 | 219 | 0.628 | -3.7254 | -1.682157 | -0.413398 | 0/6 | False |
| 15m | taker | `of_vwap_mean_reversion` | 431 | 0.714 | 229 | 0.629 | -3.9428 | -1.655207 | -0.476537 | 0/6 | False |
| 15m | maker_strict | `of_absorption_reversal` | 26 | 0.681 | 10 | 0.412 | -0.384 | -1.850341 | 1.425924 | 1/6 | False |
| 15m | maker_touch | `of_cvd_price_divergence` | 599 | 0.855 | 318 | 0.572 | -6.4592 | -1.742737 | -0.722806 | 0/6 | False |
| 15m | maker_strict | `of_cvd_price_divergence` | 571 | 0.756 | 309 | 0.507 | -7.3341 | -1.908433 | -0.898776 | 0/6 | False |
| 15m | taker | `of_cvd_price_divergence` | 602 | 0.733 | 318 | 0.504 | -7.7081 | -1.97771 | -0.980112 | 0/6 | False |
| 15m | maker_touch | `of_volume_profile_auction` | 169 | 0.879 | 82 | 0.442 | -2.0492 | -2.587048 | -0.598296 | 0/6 | False |
| 15m | maker_strict | `of_volume_profile_auction` | 161 | 0.792 | 80 | 0.399 | -2.1516 | -2.653245 | -0.726119 | 0/6 | False |
| 15m | taker | `of_volume_profile_auction` | 170 | 0.718 | 83 | 0.365 | -2.5 | -2.78496 | -0.967742 | 0/6 | False |
| 1h | maker_touch | `of_volatility_breakout` | 32 | 0.433 | 19 | 0.191 | -0.7705 | -3.750832 | -1.380205 | 0/6 | False |
| 1h | maker_strict | `of_volatility_breakout` | 30 | 0.372 | 19 | 0.187 | -0.7742 | -3.757214 | -1.39771 | 0/6 | False |
| 1h | taker | `of_volatility_breakout` | 32 | 0.401 | 19 | 0.178 | -0.7944 | -3.81701 | -1.465608 | 0/6 | False |
| 15m | taker | `of_liquidity_sweep_reclaim` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 15m | taker | `of_obi_continuation` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 15m | taker | `of_cross_venue_divergence` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 15m | maker_touch | `of_liquidity_sweep_reclaim` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 15m | maker_touch | `of_obi_continuation` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 15m | maker_touch | `of_cross_venue_divergence` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 15m | maker_strict | `of_liquidity_sweep_reclaim` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 15m | maker_strict | `of_obi_continuation` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 15m | maker_strict | `of_cross_venue_divergence` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 1h | taker | `of_absorption_reversal` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 1h | taker | `of_liquidity_sweep_reclaim` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 1h | taker | `of_obi_continuation` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 1h | taker | `of_cross_venue_divergence` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 1h | maker_touch | `of_absorption_reversal` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 1h | maker_touch | `of_liquidity_sweep_reclaim` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 1h | maker_touch | `of_obi_continuation` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 1h | maker_touch | `of_cross_venue_divergence` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 1h | maker_strict | `of_absorption_reversal` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 1h | maker_strict | `of_liquidity_sweep_reclaim` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 1h | maker_strict | `of_obi_continuation` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
| 1h | maker_strict | `of_cross_venue_divergence` | 0 | 0.0 | 0 | 0.0 | None | None | None | 0/6 | False |
