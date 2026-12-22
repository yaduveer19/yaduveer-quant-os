"""Market data replay for Phase 11 market intelligence.

Provides deterministic replay of stored market data for backtesting,
analysis, and debugging. Ensures reproducible event sequences.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from . import DataType


@dataclass
class ReplayConfig:
    """Configuration for a replay session."""
    symbol: str
    event_types: List[DataType]
    start_ts: int
    end_ts: int
    speed_multiplier: float = 1.0
    deterministic: bool = True
    seed: int = 42

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "event_types": [et.value for et in self.event_types],
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "speed_multiplier": self.speed_multiplier,
            "deterministic": self.deterministic,
            "seed": self.seed,
        }


@dataclass
class ReplayState:
    """State of a replay session."""
    config: ReplayConfig
    current_ts: int = 0
    events_replayed: int = 0
    is_running: bool = False
    is_paused: bool = False
    is_complete: bool = False
    started_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "config": self.config.to_dict(),
            "current_ts": self.current_ts,
            "events_replayed": self.events_replayed,
            "is_running": self.is_running,
            "is_paused": self.is_paused,
            "is_complete": self.is_complete,
            "started_ms": self.started_ms,
        }


class MarketDataReplay:
    """Replays market data events deterministically."""

    def __init__(self):
        self._sessions: Dict[str, ReplayState] = {}
        self._event_queues: Dict[str, List[Dict[str, Any]]] = {}

    def create_session(self, session_id: str, config: ReplayConfig) -> ReplayState:
        """Create a new replay session."""
        state = ReplayState(config=config, current_ts=config.start_ts)
        self._sessions[session_id] = state
        self._event_queues[session_id] = []
        return state

    def load_events(self, session_id: str, events: List[Dict[str, Any]]) -> int:
        """Load events into a replay session."""
        if session_id not in self._sessions:
            return 0
        # Sort by timestamp for deterministic replay
        sorted_events = sorted(events, key=lambda e: e.get("timestamp_ms", 0))
        self._event_queues[session_id] = sorted_events
        return len(sorted_events)

    def start(self, session_id: str) -> bool:
        """Start replay."""
        state = self._sessions.get(session_id)
        if not state or state.is_complete:
            return False
        state.is_running = True
        state.is_paused = False
        return True

    def pause(self, session_id: str) -> bool:
        """Pause replay."""
        state = self._sessions.get(session_id)
        if not state:
            return False
        state.is_paused = True
        state.is_running = False
        return True

    def resume(self, session_id: str) -> bool:
        """Resume replay."""
        state = self._sessions.get(session_id)
        if not state:
            return False
        state.is_paused = False
        state.is_running = True
        return True

    def stop(self, session_id: str) -> bool:
        """Stop replay."""
        state = self._sessions.get(session_id)
        if not state:
            return False
        state.is_running = False
        state.is_paused = False
        state.is_complete = True
        return True

    def get_next_event(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Get the next event in the replay."""
        state = self._sessions.get(session_id)
        if not state or not state.is_running or state.is_paused:
            return None

        queue = self._event_queues.get(session_id, [])
        if not queue:
            state.is_complete = True
            state.is_running = False
            return None

        event = queue.pop(0)
        state.current_ts = event.get("timestamp_ms", state.current_ts)
        state.events_replayed += 1

        if not queue:
            state.is_complete = True
            state.is_running = False

        return event

    def get_progress(self, session_id: str) -> Dict[str, Any]:
        """Get replay progress."""
        state = self._sessions.get(session_id)
        if not state:
            return {}
        queue = self._event_queues.get(session_id, [])
        total = state.events_replayed + len(queue)
        return {
            "session_id": session_id,
            "events_replayed": state.events_replayed,
            "events_remaining": len(queue),
            "total_events": total,
            "progress_pct": (state.events_replayed / total * 100) if total > 0 else 0.0,
            "current_ts": state.current_ts,
            "is_running": state.is_running,
            "is_paused": state.is_paused,
            "is_complete": state.is_complete,
        }

    def reset(self, session_id: str = None) -> None:
        """Reset replay state."""
        if session_id:
            self._sessions.pop(session_id, None)
            self._event_queues.pop(session_id, None)
        else:
            self._sessions.clear()
            self._event_queues.clear()
