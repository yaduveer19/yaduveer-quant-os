# Feature Research Specification

## Phase 10 Part 10C: Data and Feature Research Engine

### Feature Discovery Engine

The FeatureDiscovery module generates candidate features from 4 families:
- Returns (1m, 5m, 15m, 1h, 4h, 1d)
- Microstructure (microprice, spread, order flow imbalance)
- Volume (trade imbalance, volume ratios)
- Funding (funding rate, basis)

### Feature Engineering

Features computed with explicit causal availability timestamps:
- No future information in feature calculations
- Each feature records `available_at` timestamp
- Rolling windows respect causal ordering

### Feature Selection

Evaluation metrics:
- **Information Coefficient (IC)** — Spearman rank correlation between feature and forward returns
- **IC stability** — Consistency of IC across time periods
- **Feature redundancy** — Correlation between features (high = redundant)
- **Leakage detection** — Checks for future information
- **Feature decay** — Half-life of predictive power

### Required Feature Families

1. Returns (multi-horizon)
2. Realized volatility
3. Volume
4. Trade imbalance
5. Order flow
6. Microprice
7. Spread
8. Depth
9. Liquidity
10. Funding
11. Open interest
12. Basis
13. Cross-asset relationships
14. Time-of-day
15. Market regimes
16. Entropy
17. Autocorrelation
18. Volatility clustering

### Leakage Controls

- Purged walk-forward validation
- Embargo periods between train/test
- Explicit availability timestamps
- No random train/test split
- Out-of-sample only for final evaluation

### Feature Versioning

Every feature has:
- `feature_id` — Unique identifier
- `feature_name` — Human-readable name
- `feature_family` — Family classification
- `version` — Semantic version
- `available_at` — Causal availability timestamp
- `checksum` — Feature definition checksum

### Feature Selection Criteria

A feature is rejected if:
- IC < 0.01 (insufficient predictive power)
- IC stability < 0.5 (inconsistent)
- Leakage detected (future information)
- Redundancy with existing features > 0.9
- Feature decay half-life < 5 bars

### Feature Evaluation Pipeline

```
FeatureCandidate → FeatureEngineer → FeatureVector → FeatureSelector → Selected/Rejected
```

### Data Provenance

Every feature calculation records:
- Source dataset checksum
- Feature definition version
- Computation timestamp
- Availability lag

### Safety

- LIVE_AUTHORIZED = UNREACHABLE
- No real-money execution in feature research
- All feature calculations deterministic and reproducible