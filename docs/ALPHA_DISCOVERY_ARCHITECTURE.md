# Alpha Discovery Architecture

## Phase 10 Part 10D: Autonomous Alpha Discovery Factory

### Overview
The Alpha Discovery Factory is a 19-module system for autonomous quantitative research. It independently generates hypotheses, plans experiments, runs backtests, validates results, and promotes only eligible candidates.

### Module Inventory

| Module | Purpose |
|--------|---------|
| `alpha_supervisor.py` | Core supervisor with hypothesis and experiment management |
| `hypothesis_generator.py` | Forms testable hypotheses from returns/microstructure |
| `research_planner.py` | Task planning with dependency tracking |
| `data_requirement_engine.py` | Data requirement analysis and verification |
| `feature_discovery.py` | Feature candidate discovery |
| `feature_engineering.py` | Feature computation with causal availability |
| `feature_selection.py` | Feature evaluation (IC, stability, leakage) |
| `strategy_generator.py` | Strategy candidate generation |
| `strategy_registry.py` | Strategy lifecycle management |
| `experiment_scheduler.py` | Schedules and prioritizes experiments |
| `experiment_runner.py` | Runs experiments and records results |
| `experiment_tracker.py` | Persists and manages experiment records |
| `validation_engine.py` | Robust validation for strategy candidates |
| `robustness_engine.py` | Tests strategy robustness across conditions |
| `regime_evaluator.py` | Evaluates strategy performance across market regimes |
| `strategy_ranker.py` | Multi-objective strategy ranking |
| `strategy_lifecycle.py` | Manages strategy lifecycle transitions |
| `alpha_memory.py` | Persists research results and learns from failures |
| `research_reporter.py` | Generates research reports |

### Architecture

```
AlphaSupervisor
    ├── HypothesisGenerator
    │   ├── FeatureDiscovery
    │   └── FeatureEngineering
    ├── ResearchPlanner
    │   └── DataRequirementEngine
    ├── StrategyGenerator
    ├── ExperimentScheduler
    │   └── ExperimentRunner
    │       └── ExperimentTracker
    ├── ValidationEngine
    │   ├── RobustnessEngine
    │   └── RegimeEvaluator
    ├── StrategyRanker
    ├── StrategyLifecycle
    ├── AlphaMemory
    └── ResearchReporter
```

### Research Workflow

1. **Identify** — AlphaSupervisor scans for research opportunities
2. **Hypothesize** — HypothesisGenerator forms testable hypotheses
3. **Plan** — ResearchPlanner creates task DAG with dependencies
4. **Data** — DataRequirementEngine verifies dataset availability
5. **Features** — FeatureDiscovery + FeatureEngineering + FeatureSelection
6. **Generate** — StrategyGenerator creates strategy candidates
7. **Schedule** — ExperimentScheduler prioritizes by information gain
8. **Execute** — ExperimentRunner runs backtests with realistic costs
9. **Validate** — ValidationEngine + RobustnessEngine + RegimeEvaluator
10. **Rank** — StrategyRanker applies multi-objective scoring
11. **Lifecycle** — StrategyLifecycle manages promotion states
12. **Memory** — AlphaMemory persists all results
13. **Report** — ResearchReporter generates summaries

### Promotion States

```
experimental → research_validated → oos_validated → paper_candidate → paper_validated → testnet_candidate → live_readiness_review
```

**Live authorization remains disabled at all stages.**

### Key Design Principles

- **No manufactured edges**: System can conclude "NO VALIDATED EDGE FOUND"
- **Leakage prevention**: Purged walk-forward with embargo
- **Multiple testing correction**: Bonferroni and Benjamini-Hochberg
- **Small samples**: Labelled INCONCLUSIVE, not promoted
- **Reproducibility**: Every experiment records dataset checksum
- **Failure learning**: AlphaMemory tracks failed experiments to avoid repeats

### Safety

- LIVE_AUTHORIZED = UNREACHABLE enforced in all modules
- No real-money execution pathways
- All results auditable and reproducible
- Deterministic risk engine gates all promotions

### Data Subpackage

`python/yq/alpha_factory/data/` — For dataset acquisition and intelligence (Part 4)

### Version
alpha_factory_v1.0.0