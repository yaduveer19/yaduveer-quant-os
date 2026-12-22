# Knowledge Acquisition Specification

## Version
- **Spec Version**: 0.7.0-phase8
- **Knowledge Version**: knowledge_acquisition_v1

## Overview
The Knowledge Acquisition Engine allows YADUVEER QUANT OS to discover new
technologies, mathematical methods, trading research, open-source projects, and
data providers. The system treats all external data as untrusted and requires
verification before integration.

## Source Registry

### KnowledgeSourceRegistry
Tracks all discovered knowledge sources with full metadata.

```python
@dataclass
class KnowledgeSource:
    source_url: str                    # URL where source was found
    source_title: str                  # Title or name when available
    author_or_organization: Optional[str]  # When available
    retrieval_date: str               # ISO date string
    license: str                      # SPDX identifier or "UNKNOWN"
    version_or_commit_hash: Optional[str]  # Git commit or version
    technical_summary: str            # Brief technical description
    relevance: str                    # HIGH, MEDIUM, LOW
    verification_status: str          # VERIFIED, NOT_VERIFIED, NOT_AVAILABLE
    proposed_integration: str         # how/where it could integrate
    known_limits: str                 # Known limitations or caveats
```

### Registry Operations
- `register_source(source: KnowledgeSource)`: Add new source
- `get_source(url: str) -> Optional[KnowledgeSource]`: Retrieve by URL
- `list_sources(filter: str = None) -> List[KnowledgeSource]`: List all sources
- `update_verification(url: str, status: str)`: Update verification status
- `remove_source(url: str)`: Remove from registry

## Research Components

### WebResearchAgent
Discovers and evaluates knowledge from web sources.

**Capabilities**:
- Fetch webpage content (GET request)
- Parse HTML for relevant information
- Extract key technical details (license, version, capabilities)
- Rate limiting: max 1 request per 5 seconds per source
- User-agent: identifies as YADUVEER QUANT OS research agent
- Retry policy: 3 attempts with 2s backoff

**Output**: KnowledgeSource entry populated with extracted data

### GitHubDiscoveryAgent
Discovers open-source projects from GitHub.

**Capabilities**:
- Search repositories by topic/keyword
- Extract repository metadata (stars, forks, last commit)
- Read README for technical summary
- Check license (SPDX identifier)
- Verify recent activity (last commit within 12 months)
- Star threshold minimum: 5 stars
- Fork count analysis

**Output**: KnowledgeSource with GitHub-specific metadata

### DocumentationResearchAgent
Researches from official documentation.

**Capabilities**:
- Parse official docs (Markdown, RST)
- Extract installation instructions
- Identify required dependencies
- Note version requirements
- Extract API endpoints
- Record authentication requirements

**Output**: KnowledgeSource with documentation metadata

### APIResearchAgent
Discovers and evaluates API integrations.

**Capabilities**:
- Parse OpenAPI/Swagger specifications
- Extract endpoint catalog
- Identify authentication requirements
- Record rate limits
- Determine data coverage (instruments, historical, real-time)
- Note cost and pricing model
- Check version tracking

**Output**: Provider entry for API Discovery Registry

### AlgorithmDiscoveryAgent
Discovers mathematical algorithms and methods.

**Capabilities**:
- Search academic papers (arXiv, SSRN)
- Extract formulas and methodology
- Verify numerical stability considerations
- Check independent reference tests
- Document edge-case handling
- Assess reproducibility

**Output**: QuantMath entry with formula documentation

## License Analyzer

### License Verification
For every discovered source, save license metadata:

| License Status | Description |
|---------------|-------------|
| APACHE-2.0 | Permissive; commercial use, modification, distribution allowed |
| MIT | Permissive; minimal attribution required |
| GPL-3.0 | Copyleft; modifications must be shared under same license |
| AGPL-3.0 | Copyleft over network use |
| BSD-3-Clause | Permissive; attribution required |
| LGPL-3.0 | Linking allowed with some copyleft |
| UNKNOWN | License not determined |
| NOT_AVAILABLE | License cannot be determined |

### License Rules
- **Permissive licenses** (MIT, Apache-2.0, BSD): Allowed with attribution
- **Copyleft licenses** (GPL, AGPL): Allowed if modifications are also open-sourced
- **Proprietary/Unknown**: Requires human review; default: NOT_CONNECTED
- **No license**: Treat as UNKNOWN; assume restrictive

### License Check Workflow
```
License Analyzer → Check SPDX identifier → Verify compatibility →
Record status → If UNKNOWN → human review → Approve or reject
```

## Source Verification

### SourceVerifier
Validates discovered sources before integration.

**Verification Steps**:
1. URL accessibility (HTTP 200)
2. Content relevance (technical content present)
3. License identification (SPDX or determination)
4. Maintenance status (last update within 12 months)
5. Dependency review (no unpinned, abandoned dependencies)
6. Security scan (no known CVEs for version)
7. Attribution requirements verified

**Output**: verification_status = VERIFIED, NOT_VERIFIED, or NOT_AVAILABLE

### KnowledgeExtractor
Extracts structured data from verified sources.

**Extracted Data**:
- Technical summary (2-3 sentence overview)
- Key features or capabilities
- Version or commit hash
- Author/maintainer information
- Dependencies and their status
- Known limitations
- Relevance scoring (HIGH/MEDIUM/LOW)

## Knowledge Indexer

### KnowledgeIndexer
Indexes verified knowledge for later retrieval.

**Index Structure**:
```python
knowledge_index: Dict[str, KnowledgeSource]
# Keyed by: source_url or by technical_summary keywords
```

**Operations**:
- `add_source(source)`: Add to index
- `search(keywords: List[str]) -> List[KnowledgeSource]`: Search by keywords
- `get_by_role(role: CodingAgentRole) -> List[KnowledgeSource]`: Filter by agent role
- `get_relevant(agent_role: CodingAgentRole) -> List[KnowledgeSource]`: Get relevant sources

## Research Notebook

### ResearchNotebook
Persistent record of research activities.

**Entries**:
```python
@dataclass
class ResearchEntry:
    entry_id: str
    agent_role: CodingAgentRole
    source_url: str
    title: str
    retrieval_date: str
    findings: str  # Summary of findings
    proposed_integration: str
    verification_status: str
    approval_status: str  # PENDING, APPROVED, REJECTED
    approved_by: Optional[str]
    approved_at_ms: Optional[int]
```

### Notebook Operations
- `add_entry(entry)`: Add new research entry
- `list_entries(agent_role: Optional[CodingAgentRole] = None) -> List[ResearchEntry]`: List entries
- `get_entry(entry_id: str) -> Optional[ResearchEntry]`: Get specific entry
- `update_approval(entry_id: str, status: str, approved_by: str)`: Update approval
- `export_entries(format: str = "markdown") -> str`: Export notebook

## Knowledge Approval Manager

### KnowledgeApprovalManager
Manages approval workflow for knowledge integration.

**Workflow**:
1. Researcher proposes integration: `propose_integration(source, proposed_integration)`
2. System verifies source: `verify_source(source_url)` → VERIFIED/NOT_VERIFIED
3. If VERIFIED → present to human reviewer
4. Human approves or rejects
5. If APPROVED → record in notebook, mark for integration
6. If REJECTED → log rejection reason, mark source as NOT_CONNECTED

**Approval States**:
- PENDING: Awaiting human review
- APPROVED: Human approved; ready for integration
- REJECTED: Human rejected; source marked NOT_CONNECTED
- DEFERRED: Needs more information; revisit later

## API Discovery and Authorized Protocol Research

### API Discovery Registry

For every provider, record:
- Provider (name)
- Data category (market data, historical, real-time, etc.)
- Market coverage (global, regional, specific exchanges)
- Instruments (BTCUSDT, ETHUSDT, etc.)
- Historical coverage (date range, days available)
- Real-time availability (WebSocket YES/NO)
- REST availability (YES/NO)
- Update frequency (per-minute, per-hour, daily)
- Timestamp quality (millisecond, second, minute)
- Licensing and access conditions
- Cost (free, subscription, enterprise)
- Authentication requirements (API key, OAuth, none)
- Reliability status (HEALTHY, DEGRADED, UNAVAILABLE)
- Connector implementation status (NOT_CONNECTED, IN_DEVELOPMENT, PRODUCTION)

### Reverse Engineering Boundary

**Permitted**:
- Analyzing our own application traffic
- Inspecting documented public APIs
- Interoperability research on systems we are authorized to test
- Parsing publicly documented message formats
- Testing our own WebSocket implementations
- Reproducing behavior from documented contracts

**Prohibited**:
- Authentication bypass
- Private endpoint exploitation
- Credential extraction
- Circumvention of access controls
- Paywall or subscription bypass
- Unauthorized scraping
- Unauthorized reverse engineering of proprietary systems
- Methods to evade rate limits or bans

**When source is inaccessible or unauthorized**:
- Record as NOT_AVAILABLE or NOT_AUTHORIZED
- Find official alternative
- Document ambiguity; request clarification

## Quant Mathematical Intelligence

### Structure: python/yq/quant_math/

Organized into 6 categories:

#### 1. Probability and Statistics
- Probability distributions (Gaussian, Bernoulli, Binomial, Poisson)
- Conditional probability: P(A|B) = P(A∧B) / P(B)
- Bayesian inference: P(θ|D) ∝ P(D|θ) × P(θ)
- Hypothesis testing: H0 vs H1, p-value, significance level α=0.05
- Confidence intervals: x̄ ± z × σ/√n
- Bootstrap: resampling with replacement, B=1000 replications
- Monte Carlo: random sampling for numerical integration
- Multiple-testing correction: Bonferroni (α/𝑚), Benjamini-Hochberg
- Sequential testing: SPRT, sequential probability ratio test

#### 2. Time Series
- Stationarity: ADF test (augmented Dickey-Fuller), KPSS test
- Autocorrelation: ρₖ = Cov(Xₜ, Xₜ₊ₖ) / Var(Xₜ)
- Partial autocorrelation: PACF, Yule-Walker equations
- AR(p): Xₜ = ϕ₁Xₜ₋₁ + ... + ϕₚXₜ₋ₚ + εₜ
- MA(q): Xₜ = εₜ + θ₁εₜ₋₁ + ... + θqεₜ₋q
- ARIMA(p,d,q): ARIMA model with differencing d
- GARCH(p,q): conditional variance modeling
- Regime switching: Hidden Markov Model regimes
- Change-point detection: PELT algorithm, binary segmentation
- Cointegration: Engle-Granger two-step, Johansen test
- Kalman filtering: state-space model, predict-update cycle

#### 3. Market Microstructure
- Bid-ask spread: spread = ask - bid
- Microprice: microprice = (bid×ask−ask+bid) / (2×best_bid×best_ask)
- Order Book Imbalance: OBI = (bid_qty−ask_qty) / (bid_qty+ask_qty)
- Order Flow Imbalance: OFI = Σ sign(trade_price − mid_price)
- Trade sign estimation: Lee-Buysse classifier
- Cumulative volume delta: CVD = Σ (volume_sell − volume_buy)
- Queue position proxies: VWAP, volume-weighted metrics
- Market impact: temporary impact + permanent impact
- Adverse selection: inventory risk, order cancellation rate
- Execution cost: spread + market impact + delay costs

#### 4. Derivatives and Risk
- Funding rate: funding_apr_pct funding payment per annum
- Basis: basis = mark_price − index_price
- Open interest: OI = number of outstanding contracts
- Volatility surface: IV_k strikes, τ tenors
- Implied volatility: IV from option price via Black-Scholes
- Greeks: δ/Γ/θ/ν/ρ definitions and formulas
- Options payoff: max(S-K, 0) for call, max(K-S, 0) for put
- Liquidation risk: liquidation_price, margin ratio
- Exposure and concentration: Herfindahl-Hirschman Index
- Tail risk: VaR (Value at Risk), ES (Expected Shortfall)

#### 5. Portfolio and Optimization
- Mean-variance optimization: w* = Σ⁻¹(μ−rf1) / (1ᵀΣ⁻¹(μ−rf1))
- Risk parity: equal risk contribution across assets
- Kelly with fractional constraints: f* = (bp−q)/b, f≤f_max
- Drawdown-aware allocation: max drawdown constraint
- Correlation and covariance: ρᵢⱼ = Cov(Rᵢ,Rⱼ) / (σᵢσⱼ)
- Robust optimization: uncertainty set, worst-case returns
- Transaction-cost-aware allocation: γ‖Δw‖₁ penalty

#### 6. Strategy Validation
- Purged walk-forward validation: expanding window, purge bars
- Embargo: exclude bars within purge window
- Out-of-sample testing: OOS period separate from in-sample
- Deflated Sharpe Ratio: dsr = (SR − μ_SR) / σ_SR
- Probability of Backtest Overfitting: PBO > 50% risk
- Parameter sensitivity: one-factor at a time (OAT) analysis
- Regime robustness: performance across TREND/RANGE/HIGH_VOL
- Bootstrap confidence intervals: B=1000, percentile method
- Net expectancy: E = (W×P_win) − (L×P_loss)
- Profit factor: PF = Gross Win / Gross Loss
- Risk of ruin: Ruin probability given capital, edge, volatility

### Every Formula Must Have:
- Mathematical definition (equation number if applicable)
- Variable definitions (symbol, unit, range)
- Input validation (bounds checking, NaN handling)
- Numerical stability considerations (avoid division by zero, log(0))
- Independent reference tests (pytest test functions)
- Edge-case tests (zero, negative, extreme values)
- Documentation (refe
rence, citation, use-case)
- Known limitations (when formula breaks down, assumptions)

## Trading Arena One Research & Compatibility

### Compatibility Research Document
`docs/TRADING_ARENA_ONE_COMPATIBILITY_RESEARCH.md`

**Investigation Areas**:
- Competition rules (where publicly available)
- Evaluation methodology
- Supported assets
- Supported exchanges
- Starting capital
- Leverage limits
- Trading fees
- Funding charges
- Maximum drawdown rules
- Daily loss limits
- Position restrictions
- Execution requirements
- API availability
- Submission requirements
- Ranking metrics
- Competition dates

**If platform cannot be identified**:
- Document ambiguity
- Request clarification
- Build simulation-compatible adapter interface only

**No live trading or competition submission** in this phase.

## Resource and Performance Design

### Constrained Hardware
- Windows 11 laptop, 8 GB RAM
- Lazy-loaded agents
- Bounded queues
- Resource-aware scheduling
- Async I/O where appropriate
- Configurable concurrency
- Lightweight persistence
- No unnecessary background workers
- No unmeasured infrastructure expansion

### Do Not Introduce
- Kafka, Kubernetes, large distributed databases
- Heavyweight services without benchmark evidence

### Measure Actual
- CPU, RAM, queue latency, processing latency

### Use Rust Only
- Where a measured bottleneck justifies it

## Testing and Acceptance

### New Deterministic Tests

1. Coding agent lifecycle
2. Coding task scheduling
3. Agent permissions
4. Provider capability discovery
5. Provider failure handling
6. Task cancellation
7. Patch isolation
8. Approval workflow
9. Git safety
10. Knowledge source verification
11. License metadata
12. API schema parsing
13. API discovery boundaries
14. Quant mathematical formulas
15. Formula numerical stability
16. UI/backend integration
17. Persistence and recovery

### Test Commands and Results
- `python -m pytest -q -o addopts=""` → 187 passed, 1 skipped
- `python -m pytest tests/test_phase6_research.py -v` → 31 passed
- All new unit tests run and report actual results
- Static analysis (e.g., pyright, ruff) run and results reported
- Security checks run and results reported
- Import checks: all modules importable without error
- UI build checks: FastAPI app starts on 127.0.0.1:8000
- Resource benchmarks: CPU and RAM measurements reported

## Required Deliverables

- `docs/PHASE8_INITIAL_AUDIT.md` ✅ Created
- `docs/CODING_HARNESS_ARCHITECTURE.md` ✅ Created
- `docs/CODING_AGENT_SPEC.md` ✅ Created
- `docs/KNOWLEDGE_ACQUISITION_SPEC.md` ✅ Created
- `docs/API_DISCOVERY_SPEC.md` — to be created
- `docs/QUANT_MATH_LIBRARY_SPEC.md` — to be created
- `docs/TRADING_ARENA_ONE_COMPATIBILITY_RESEARCH.md` — to be created
- `docs/PHASE8_IMPLEMENTATION_REPORT.md` — to be created at end

## Revision History

| Date | Version | Changes |
|------|---------|---------|
| 2026-12-22 | 0.7.0-phase8 | Initial knowledge acquisition spec |