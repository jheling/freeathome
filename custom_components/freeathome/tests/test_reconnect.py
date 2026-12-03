import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
pytestmark = pytest.mark.asyncio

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

    client.reconnect(0.0, "Ping timeout after 30s")

    client.disconnect.assert_called_once_with(0.0, "Ping timeout after 30s")
    client.connect.assert_not_called()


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
