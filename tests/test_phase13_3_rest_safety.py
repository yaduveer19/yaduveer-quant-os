"""Phase 13.3 — REST and order-lifecycle safety re-audit tests.

New tests that exercise the safety invariants using mocks and deterministic
failure injection. No real orders are sent. No production authenticated endpoints.
"""
import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from unittest.mock import patch, MagicMock
import pytest
import httpx

from yq.live_execution.binance_rest import (
    BinanceRestClient, BinanceRestConfig, RestResponse,
)


def _mock_response(status_code=200, data=None, headers=None, json_data=None):
    """Create a mock httpx.Response."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = {"content-type": "application/json", **(headers or {})}
    resp.json.return_value = json_data or data or {}
    resp.text = "mock"
    return resp


class TestAmbiguousResponse:
    """Verify AMBIGUOUS is returned for non-idempotent failures."""

    def test_timeout_returns_ambiguous(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        with patch.object(client._client, "post") as mock_post:
            mock_post.side_effect = httpx.TimeoutException("timeout")
            r = client._request("POST", "/fapi/v1/order", {})
            assert r.ambiguous is True
            assert r.ok is False
        client.close()

    def test_connect_error_returns_ambiguous(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        with patch.object(client._client, "post") as mock_post:
            mock_post.side_effect = httpx.ConnectError("connect error")
            r = client._request("POST", "/fapi/v1/order", {})
            assert r.ambiguous is True
        client.close()

    def test_5xx_returns_ambiguous(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        with patch.object(client._client, "post") as mock_post:
            mock_post.return_value = _mock_response(503, {})
            r = client._request("POST", "/fapi/v1/order", {})
            assert r.ambiguous is True
        client.close()

    def test_binance_1001_returns_ambiguous(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        with patch.object(client._client, "post") as mock_post:
            mock_post.return_value = _mock_response(400, {"code": -1001, "msg": "Internal error"})
            r = client._request("POST", "/fapi/v1/order", {})
            assert r.ambiguous is True
        client.close()

    def test_binance_1021_returns_ambiguous(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        with patch.object(client._client, "post") as mock_post:
            mock_post.return_value = _mock_response(400, {"code": -1021, "msg": "Timestamp out of range"})
            r = client._request("POST", "/fapi/v1/order", {})
            assert r.ambiguous is True
        client.close()


class TestCallerParamMutation:
    """Verify caller params are never mutated."""

    def test_params_not_mutated(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        original = {"symbol": "BTCUSDT", "quantity": 0.001}
        original_copy = dict(original)
        with patch.object(client._client, "get") as mock_get:
            mock_get.return_value = _mock_response(200, {})
            r = client._request("GET", "/fapi/v1/ticker/24hr", original)
        assert original == original_copy
        assert "timestamp" not in original
        assert "signature" not in original
        client.close()

    def test_signed_params_not_mutated(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        original = {"symbol": "BTCUSDT"}
        original_copy = dict(original)
        with patch.object(client._client, "get") as mock_get:
            mock_get.return_value = _mock_response(200, {})
            r = client._request("GET", "/fapi/v1/order", original)
        assert original == original_copy
        client.close()


class TestSecretRedaction:
    """Verify secrets are not exposed in errors."""

    def test_timeout_error_no_secret(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com", api_secret="supersecret123")
        client = BinanceRestClient(cfg)
        with patch.object(client._client, "post") as mock_post:
            mock_post.side_effect = httpx.TimeoutException("timeout")
            r = client._request("POST", "/fapi/v1/order", {})
            assert "supersecret123" not in str(r.error)
            assert "supersecret123" not in str(r.data)
        client.close()

    def test_connect_error_no_secret(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com", api_secret="supersecret123")
        client = BinanceRestClient(cfg)
        with patch.object(client._client, "post") as mock_post:
            mock_post.side_effect = httpx.ConnectError("connect error")
            r = client._request("POST", "/fapi/v1/order", {})
            assert "supersecret123" not in str(r.error)
        client.close()

    def test_error_message_generic(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        with patch.object(client._client, "post") as mock_post:
            mock_post.side_effect = Exception("some internal detail")
            r = client._request("POST", "/fapi/v1/order", {})
            assert "some internal detail" not in str(r.error)
        client.close()


class TestProductionAuthBlock:
    """Verify production authenticated endpoints are blocked."""

    def test_production_auth_blocked(self):
        cfg = BinanceRestConfig(environment="production_auth", base_url="https://fapi.binance.com", api_key="test_key", api_secret="test_secret")
        client = BinanceRestClient(cfg)
        r = client._request("GET", "/fapi/v2/account", {}, signed=True)
        assert r.ok is False
        assert r.error == "PRODUCTION_AUTHENTICATED_ENDPOINTS_BLOCKED"
        client.close()


class TestRetryAfter:
    """Verify Retry-After header is honoured."""

    def test_retry_after_parsed(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        with patch.object(client._client, "get") as mock_get:
            mock_get.return_value = _mock_response(429, {}, headers={"Retry-After": "5"})
            r = client._request("GET", "/fapi/v1/ping", {})
            assert r.retry_after_ms == 5000
        client.close()


class TestAmbiguousCancellation:
    """Verify ambiguous cancellation handling."""

    def test_cancel_returns_ambiguous_on_timeout(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        with patch.object(client._client, "delete") as mock_delete:
            mock_delete.side_effect = httpx.TimeoutException("timeout")
            r = client._request("DELETE", "/fapi/v1/order", {"symbol": "BTCUSDT", "orderId": 123})
            assert r.ambiguous is True
            assert r.ok is False
        client.close()


class TestEnvironmentGuard:
    """Verify environment guard blocks non-Testnet order placement."""

    def test_place_order_blocked_on_production(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        r = client.place_order({"symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": 0.001})
        assert r.ok is False
        assert "TESTNET" in r.error or "REQUIRES_TESTNET" in r.error or "GUARD" in r.error
        client.close()

    def test_cancel_order_blocked_on_production(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        r = client.cancel_order("BTCUSDT", order_id=123)
        assert r.ok is False
        client.close()

    def test_query_order_blocked_on_production(self):
        cfg = BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com")
        client = BinanceRestClient(cfg)
        r = client.query_order("BTCUSDT", order_id=123)
        assert r.ok is False
        client.close()


class TestSafetyInvariant:
    """Verify safety invariants are preserved."""

    def test_live_authorized_unreachable(self):
        from yq.live_execution import LIVE_AUTHORIZED
        assert LIVE_AUTHORIZED == "UNREACHABLE"
