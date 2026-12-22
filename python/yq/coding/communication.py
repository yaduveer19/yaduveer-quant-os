"""Coding Agent Communication — typed event bus for coding agents."""

from __future__ import annotations

import time
import uuid
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Set

from .contracts import CodingAgentContract


class CodingAgentCommunication:
    """Typed communication layer for coding agents.

    Supports pub/sub, request/response, bounded queues, correlation IDs,
    duplicate detection, audit logging.
    """

    def __init__(self, max_queue_size: int = 1000):
        self._max_queue_size = max_queue_size
        self._subscribers: Dict[str, Set[str]] = defaultdict(set)  # message_type -> agent_ids
        self._queues: Dict[str, List[Any]] = defaultdict(list)  # agent_id -> messages
        self._seen_ids: Set[str] = set()
        self._audit_log: List[Dict[str, Any]] = []
        self._max_seen = 10000

    def subscribe(self, agent_id: str, message_type: str) -> bool:
        """Subscribe agent to a message type."""
        if agent_id not in self._subscribers[message_type]:
            self._subscribers[message_type].add(agent_id)
            return True
        return False

    def publish(self, message: Dict[str, Any]) -> bool:
        """Publish a message to subscribers."""
        msg_id = message.get("message_id", str(uuid.uuid4()))
        if msg_id in self._seen_ids:
            self._audit_log.append({
                "event": "DUPLICATE_MESSAGE",
                "message_id": msg_id,
                "timestamp_ms": int(time.time() * 1000),
            })
            return False
        self._seen_ids.add(msg_id)
        if len(self._seen_ids) > self._max_seen:
            # Remove oldest (simple: clear and rebuild)
            self._seen_ids = set(list(self._seen_ids)[-self._max_seen:])

        msg_type = message.get("message_type", "EVENT")
        dest = message.get("destination_agent_id")
        if dest:
            self._enqueue(dest, message)
        else:
            for agent_id in self._subscribers.get(msg_type, set()):
                self._enqueue(agent_id, message)

        self._audit_log.append({
            "event": "MESSAGE_PUBLISHED",
            "message_id": msg_id,
            "message_type": msg_type,
            "timestamp_ms": int(time.time() * 1000),
        })
        return True

    def request(self, message: Dict[str, Any], timeout_ms: int = 5000) -> Optional[Dict[str, Any]]:
        """Send request and wait for response (simulated)."""
        msg_id = message.get("message_id", str(uuid.uuid4()))
        correlation_id = message.get("correlation_id", msg_id)
        message["correlation_id"] = correlation_id

        # In a real implementation, this would wait for response
        # For now, return None (no response yet)
        self.publish(message)
        return None

    def _enqueue(self, agent_id: str, message: Dict[str, Any]) -> bool:
        """Enqueue message for agent (bounded)."""
        if len(self._queues[agent_id]) >= self._max_queue_size:
            self._event_log_append("QUEUE_FULL", agent_id)
            return False
        self._queues[agent_id].append(message)
        return True

    def _event_log_append(self, event: str, agent_id: str) -> None:
        """Log queue event."""
        self._audit_log.append({
            "event": event,
            "agent_id": agent_id,
            "timestamp_ms": int(time.time() * 1000),
        })

    def dequeue(self, agent_id: str) -> Optional[Dict[str, Any]]:
        """Get next message for agent."""
        queue = self._queues.get(agent_id, [])
        if not queue:
            return None
        return queue.pop(0)

    def get_audit_log(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Get recent audit entries."""
        return self._audit_log[-limit:]

    def stats(self) -> Dict[str, Any]:
        """Get communication statistics."""
        return {
            "subscribers": {k: len(v) for k, v in self._subscribers.items()},
            "queues": {k: len(v) for k, v in self._queues.items()},
            "seen_messages": len(self._seen_ids),
            "audit_entries": len(self._audit_log),
        }
