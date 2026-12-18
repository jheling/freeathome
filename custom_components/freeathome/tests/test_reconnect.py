import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
pytestmark = pytest.mark.asyncio

from fah import pfreeathome
from fah.pfreeathome import Client, FreeAtHomeSysApp


def make_client(**kwargs):
    """Build a client without connecting to anything."""
    return Client("user@192.0.2.1/hass", "secret", "192.0.2.1", 5222, "2.2.0", **kwargs)


async def test_reconnect_stays_a_method():
    """The ping keepalive of slixmpp calls reconnect() on a ping timeout.

    A bool attribute of the same name used to replace the method, and every
    ping timeout ended in "TypeError: 'bool' object is not callable".
    """
    client = make_client(reconnect=True)

    assert callable(client.reconnect)
    assert client.auto_reconnect is True


async def test_reconnect_only_disconnects():
    """_disconnected() does the reconnect, so reconnect() must not connect too."""
    client = make_client()
    client.disconnect = MagicMock()
    client.connect = MagicMock()

    client.reconnect(2.0, "Reconnecting")

    client.disconnect.assert_called_once_with(2.0, "Reconnecting")
    client.connect.assert_not_called()


def ping_timeouts(client, monkeypatch, times):
    """Report a ping timeout at each of the given monotonic times."""
    for now in times:
        # Only the module's view of the clock, the event loop keeps the real one.
        monkeypatch.setattr(pfreeathome, "time", SimpleNamespace(monotonic=lambda now=now: now))
        client.reconnect(0.0, "Ping timeout after 30s")


async def test_single_ping_timeouts_keep_the_connection(monkeypatch):
    client = make_client()
    client.disconnect = MagicMock()

    ping_timeouts(client, monkeypatch, [1000, 1060])

    client.disconnect.assert_not_called()


async def test_three_ping_timeouts_in_a_row_reconnect(monkeypatch):
    client = make_client()
    client.disconnect = MagicMock()

    ping_timeouts(client, monkeypatch, [1000, 1060, 1120])

    client.disconnect.assert_called_once_with(0.0, "Ping timeout after 30s")


async def test_an_answered_ping_starts_the_count_again(monkeypatch):
    client = make_client()
    client.disconnect = MagicMock()

    # The gap of 300 s means that pings in between were answered.
    ping_timeouts(client, monkeypatch, [1000, 1060, 1360, 1420])

    client.disconnect.assert_not_called()


async def test_lost_connection_is_restored(monkeypatch):
    client = make_client(reconnect=True)
    client.sysap_connect = MagicMock()
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    await client._disconnected(None)

    assert client.connecting_in_error()
    client.sysap_connect.assert_called_once()


async def test_no_reconnect_after_a_wanted_disconnect(monkeypatch):
    sysap = FreeAtHomeSysApp("192.0.2.1", "user", "secret")
    client = make_client(reconnect=True)
    client.disconnect = MagicMock()
    client.sysap_connect = MagicMock()
    sysap.xmpp = client
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    await sysap.disconnect()
    await client._disconnected(None)

    assert client.auto_reconnect is False
    client.disconnect.assert_called_once()
    client.sysap_connect.assert_not_called()
