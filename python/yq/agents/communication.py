"""Typed event-driven communication layer for agents.

Supports publish/subscribe, request/response, task assignment, task completion,
failure notification, agent health updates, research result sharing,
strategy candidate publication, and risk veto publication.

Features:
- Typed message schemas
- Unique message IDs
- Correlation IDs
- Timestamps
- Source and destination
- Message version
- Bounded queues
- Timeout handling
- Retry handling
- Duplicate detection
- Audit logging
"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from typing import Any, Callable, Dict, List, Optional, Set

from .contracts import AgentMessage, MessageType

MAX_QUEUE_SIZE = 1000


class AgentBus:
    """Typed event bus for agent communication.

    Supports:
    - Publish/subscribe (broadcast and directed)
    - Request/response with correlation IDs
    - Duplicate detection
    - Bounded queues per destination
    - Audit logging
    """

    def __init__(self, max_queue_size: int = MAX_QUEUE_SIZE):
        self.max_queue_size = max_queue_size
        # Subscriber registry: message_type -> set of agent_ids
        self._subscribers: dict[MessageType, Set[str]] = defaultdict(set)
        # Agent inboxes: agent_id -> deque of messages
        self._inboxes: dict[str, deque] = defaultdict(lambda: deque(maxlen=max_queue_size))
        # Broadcast queue
        self._broadcast_queue: deque = deque(maxlen=max_queue_size)
        # Pending requests: correlation_id -> request message
        self._pending_requests: dict[str, AgentMessage] = {}
        # Duplicate detection: message_id set
        self._seen_messages: set[str] = set()
        # Audit log
        self._audit_log: list[dict] = []
        # Message handlers: agent_id -> callback
        self._handlers: dict[str, Callable[[AgentMessage], None]] = {}

    def subscribe(self, agent_id: str, message_type: MessageType) -> None:
        """Subscribe an agent to a message type."""
        self._subscribers[message_type].add(agent_id)

    def unsubscribe(self, agent_id: str, message_type: MessageType) -> None:
        """Unsubscribe an agent from a message type."""
        self._subscribers[message_type].discard(agent_id)

    def register_handler(self, agent_id: str, handler: Callable[[AgentMessage], None]) -> None:
        """Register a message handler for an agent."""
        self._handlers[agent_id] = handler

    def publish(self, message: AgentMessage) -> bool:
        """Publish a message to the bus.

        Returns True if the message was accepted, False if duplicate or invalid.
        """
        # Duplicate detection
        if message.message_id in self._seen_messages:
            self._audit_log.append({
                "action": "DUPLICATE_MESSAGE",
                "message_id": message.message_id,
                "timestamp_ms": int(time.time() * 1000),
            })
            return False

        self._seen_messages.add(message.message_id)
        # Bound the seen set
        if len(self._seen_messages) > 10000:
            # Remove oldest entries (approximate)
            self._seen_messages = set(list(self._seen_messages)[-5000:])

        # Audit log
        self._audit_log.append({
            "action": "MESSAGE_PUBLISHED",
            "message_id": message.message_id,
            "message_type": message.message_type.value,
            "source": message.source_agent_id,
            "destination": message.destination_agent_id,
            "timestamp_ms": message.timestamp_ms,
        })

        # Determine recipients
        if message.destination_agent_id:
            # Directed message
            self._inboxes[message.destination_agent_id].append(message)
            self._deliver_to_handler(message.destination_agent_id, message)
        else:
            # Broadcast: deliver to all subscribers of this message type
            recipients = self._subscribers.get(message.message_type, set())
            for agent_id in recipients:
                if agent_id != message.source_agent_id:  # don't send to self
                    self._inboxes[agent_id].append(message)
                    self._deliver_to_handler(agent_id, message)

        return True

    def request(self, message: AgentMessage, timeout_ms: int = 5000) -> Optional[AgentMessage]:
        """Send a request and wait for a response (synchronous).

        Uses correlation_id to match responses.
        """
        if not message.correlation_id:
            message.correlation_id = uuid.uuid4().hex[:16].upper()

        self._pending_requests[message.correlation_id] = message
        self.publish(message)

        # Wait for response
        deadline = time.time() + (timeout_ms / 1000.0)
        while time.time() < deadline:
            # Check inboxes for response
            for agent_id, inbox in self._inboxes.items():
                for msg in list(inbox):
                    if (msg.correlation_id == message.correlation_id and
                        msg.message_type == MessageType.RESPONSE):
                        inbox.remove(msg)
                        self._pending_requests.pop(message.correlation_id, None)
                        return msg
            time.sleep(0.01)

        # Timeout
        self._pending_requests.pop(message.correlation_id, None)
        self._audit_log.append({
            "action": "REQUEST_TIMEOUT",
            "correlation_id": message.correlation_id,
            "timeout_ms": timeout_ms,
            "timestamp_ms": int(time.time() * 1000),
        })
        return None

    def respond(self, original_message: AgentMessage, response_payload: dict,
               source_agent_id: str) -> AgentMessage:
        """Create and publish a response to a request."""
        response = AgentMessage(
            message_type=MessageType.RESPONSE,
            source_agent_id=source_agent_id,
            destination_agent_id=original_message.source_agent_id,
            payload=response_payload,
            correlation_id=original_message.correlation_id,
        )
        self.publish(response)
        return response

    def get_messages(self, agent_id: str, limit: int = 50) -> List[AgentMessage]:
        """Get messages from an agent's inbox."""
        inbox = self._inboxes.get(agent_id, deque())
        return list(inbox)[-limit:]

    def clear_inbox(self, agent_id: str) -> int:
        """Clear an agent's inbox. Returns number of messages cleared."""
        inbox = self._inboxes.get(agent_id, deque())
        count = len(inbox)
        inbox.clear()
        return count

    def _deliver_to_handler(self, agent_id: str, message: AgentMessage) -> None:
        """Deliver message to registered handler if available."""
        handler = self._handlers.get(agent_id)
        if handler:
            try:
                handler(message)
            except Exception as e:
                self._audit_log.append({
                    "action": "HANDLER_ERROR",
                    "agent_id": agent_id,
                    "message_id": message.message_id,
                    "error": str(e),
                    "timestamp_ms": int(time.time() * 1000),
                })

    def get_audit_log(self, limit: int = 100) -> List[dict]:
        return list(self._audit_log[-limit:])

    def get_subscribers(self, message_type: MessageType) -> Set[str]:
        return set(self._subscribers.get(message_type, set()))

    def get_stats(self) -> dict:
        return {
            "total_subscribers": sum(len(v) for v in self._subscribers.values()),
            "total_inboxes": len(self._inboxes),
            "total_messages_seen": len(self._seen_messages),
            "pending_requests": len(self._pending_requests),
            "audit_log_size": len(self._audit_log),
        }

    def reset(self) -> None:
        """Reset the bus (for testing)."""
        self._subscribers.clear()
        self._inboxes.clear()
        self._broadcast_queue.clear()
        self._pending_requests.clear()
        self._seen_messages.clear()
        self._audit_log.clear()
        self._handlers.clear()


# Singleton global bus
_global_bus: Optional[AgentBus] = None


def get_global_bus() -> AgentBus:
    global _global_bus
    if _global_bus is None:
        _global_bus = AgentBus()
    return _global_bus


def reset_global_bus() -> None:
    global _global_bus
    _global_bus = None
