# Autopilot Supervisor

## Overview

The Autopilot Supervisor coordinates all system components including market data
collection, data validation, research scheduling, experiment execution, strategy
lifecycle, paper trading, risk monitoring, failure recovery, persistent memory,
and reporting.

## Operating Modes

1. OBSERVE: Monitor only, no actions
2. COLLECT_DATA: Active data collection
3. RESEARCH: Running research experiments
4. BACKTEST: Backtesting strategies
5. VALIDATE: Validating strategies
6. PAPER_TRADE: Paper trading active
7. SUSPENDED: Suspended due to error or risk breach
8. SAFE_SHUTDOWN: Graceful shutdown in progress

## Features

- Persistent state (survives restarts)
- Audit record for every important decision
- Deterministic scheduling
- Bounded resource consumption
- No unbounded loops or queues
- No uncontrolled agent spawning
- Failure recovery with checkpointing
- Component registration and health monitoring

## Safety

- LIVE_AUTHORIZED = UNREACHABLE
- No real-money execution
- No self-modification of safety policies
- No credential extraction
- No access-control bypass
- No disabling of risk controls
- No self-granted permissions
- No unapproved external deployment
