"""Shared test setup: no test ever asks a real store. GOG and Microsoft Store lookups answer "not sold there" unless
a test patches them (redbot/stores.py)."""

from unittest.mock import AsyncMock

import pytest

from redbot import stores


@pytest.fixture(autouse=True)
def _no_store_lookups(monkeypatch):
    monkeypatch.setattr(stores, "gog_price", AsyncMock(return_value=None))
    monkeypatch.setattr(stores, "ms_find", AsyncMock(return_value=None))
    monkeypatch.setattr(stores, "ms_price", AsyncMock(return_value=None))
