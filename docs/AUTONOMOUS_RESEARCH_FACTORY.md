# Autonomous Research Factory

## Overview

The Autonomous Research Factory integrates the existing Alpha Factory with
market data intelligence to create an autonomous research workflow.

## Research Workflow

1. Observe market conditions
2. Detect potential market behavior
3. Generate testable hypothesis
4. Determine required data
5. Check data availability and quality
6. Generate candidate features
7. Test feature stability
8. Generate strategy candidates
9. Backtest candidates
10. Run out-of-sample validation
11. Run robustness tests
12. Compare candidates
13. Reject weak candidates
14. Promote qualified candidates to paper trading
15. Monitor and record performance

## Components

### Alpha Factory (Existing)
- `alpha_supervisor.py`: Hypothesis/experiment lifecycle
- `hypothesis_generator.py`: Hypothesis generation
- `feature_discovery.py`: Feature candidate discovery
- `feature_engineering.py`: Feature computation with causal availability
- `feature_selection.py`: IC, stability, leakage detection
- `strategy_generator.py`: Strategy candidate generation
- `validation_engine.py`: Walk-forward, bootstrap, Monte Carlo
- `robustness_engine.py`: Parameter sensitivity, regime stability
- `strategy_ranker.py`: Strategy scoring and ranking
- `strategy_lifecycle.py`: State machine management

### Research Agents
- Market intelligence agent
- Data quality agent
- Microstructure research agent
- Feature research agent
- Strategy research agent
- Statistical validation agent
- Portfolio research agent
- Risk supervision agent
- Paper-trading monitoring agent
- Research reporting agent

## State Distinctions

| State | Meaning |
|-------|---------|
| REGISTERED | Module is imported and available |
| IMPLEMENTED | Code exists |
| RUNNING | Currently executing |
| EXECUTED | Has been run |
| TESTED | Has passing tests |
| VALIDATED | Independently verified |

## Safety

- LIVE_AUTHORIZED = UNREACHABLE
- No real-money execution
- All strategies paper-traded only
- Strategies suspended on degradation
