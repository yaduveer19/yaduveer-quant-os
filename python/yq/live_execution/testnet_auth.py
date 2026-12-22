"""Testnet authentication and credential management for Binance USD-M Futures.

Credentials are read from environment variables only.
Never committed, never logged, never exposed to frontend or LLM.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from .binance_rest import BinanceRestClient, BinanceRestConfig, TESTNET_BASE


@dataclass
class TestnetCredentials:
    """Testnet API credentials (never logged)."""
    api_key: str = ""
    api_secret: str = ""
    source: str = "none"  # env | none

    def is_configured(self) -> bool:
        return bool(self.api_key and self.api_secret)

    def redacted(self) -> dict:
        """Return redacted representation (never expose secrets)."""
        return {
            "configured": self.is_configured(),
            "api_key_prefix": self.api_key[:4] + "..." if self.api_key else "",
            "source": self.source,
        }


def load_testnet_credentials() -> TestnetCredentials:
    """Load Testnet credentials from environment variables.

    Environment variables:
    - BINANCE_TESTNET_API_KEY
    - BINANCE_TESTNET_API_SECRET

    Returns TESTNET_CREDENTIALS_NOT_CONFIGURED status if missing.
    """
    api_key = os.environ.get("BINANCE_TESTNET_API_KEY", "").strip()
    api_secret = os.environ.get("BINANCE_TESTNET_API_SECRET", "").strip()

    if api_key and api_secret:
        return TestnetCredentials(api_key=api_key, api_secret=api_secret, source="env")

    return TestnetCredentials(api_key="", api_secret="", source="none")


def create_testnet_client() -> tuple[Optional[BinanceRestClient], str]:
    """Create a Testnet REST client if credentials are configured.

    Returns (client, status) where status is:
    - "OK" if client created successfully
    - "TESTNET_CREDENTIALS_NOT_CONFIGURED" if credentials missing
    """
    creds = load_testnet_credentials()
    if not creds.is_configured():
        return None, "TESTNET_CREDENTIALS_NOT_CONFIGURED"

    config = BinanceRestConfig(
        environment="testnet",
        base_url=TESTNET_BASE,
        api_key=creds.api_key,
        api_secret=creds.api_secret,
    )
    client = BinanceRestClient(config)
    return client, "OK"


def create_public_client() -> BinanceRestClient:
    """Create a production public (read-only) REST client."""
    config = BinanceRestConfig(
        environment="production_public",
        base_url="https://fapi.binance.com",
    )
    return BinanceRestClient(config)
