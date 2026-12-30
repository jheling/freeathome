import pytest
pytestmark = pytest.mark.asyncio

import os
from async_mock import patch, AsyncMock

from fah.pfreeathome import Client
from fah.devices.fah_timer_program import FahTimerProgram
from common import load_fixture, init_client_state

FIXTURE = load_fixture("4A00_timer_program.xml")

UPDATE_OFF = """<?xml version="1.0" encoding="UTF-8"?>
<project type="update">
    <devices>
        <device serialNumber="FFFF4A00000A" state="modified" commissioningState="ready">
            <channels>
                <channel state="modified" i="ch0000">
                    <outputs>
                        <dataPoint state="modified" i="odp0000" full="false">
                            <value>0</value>
                        </dataPoint>
                    </outputs>
                </channel>
            </channels>
        </device>
    </devices>
</project>"""


@pytest.fixture(autouse=True)
def no_delay():
    with patch("fah.devices.fah_timer_program.MODIFY_CHECK_DELAY", 0):
        yield


@pytest.fixture(autouse=True)
def mock_init():
    with patch("fah.pfreeathome.Client.__init__", init_client_state):
        yield


async def get_program():
    client = Client()
    client.set_datapoint = AsyncMock()
    client._host = "localhost"
    client.component_path = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    await client.find_devices(True)
    devices = client.get_devices("switch")
    assert len(devices) == 1
    assert isinstance(devices[0], FahTimerProgram)
    return client, devices[0]


@patch("fah.pfreeathome.Client.get_config", return_value=FIXTURE)
class TestTimerProgram:
    async def test_found_without_room(self, _):
        client, program = await get_program()
        assert program.name == "Timer Kids"
        assert program.device_info["name"] == "Timer Kids"
        assert program.lookup_key == "FFFF4A00000A/ch0000"
        assert program.is_on() is True

    async def test_switching(self, _):
        client, program = await get_program()
        await program.turn_off()
        client.set_datapoint.assert_called_once_with("FFFF4A00000A", "ch0000", "idp0000", "0")
        # Only the SysAP decides about the state
        assert program.is_on() is True

        await client.update_devices(UPDATE_OFF)
        assert program.is_on() is False
        # A push update has no timers and leaves the known ones alone
        assert len(program.timers) == 2

        client.set_datapoint.reset_mock()
        await program.turn_on()
        client.set_datapoint.assert_called_once_with("FFFF4A00000A", "ch0000", "idp0000", "1")

    async def test_timers(self, _):
        client, program = await get_program()
        assert program.timers == [
            {
                "id": "tmr1",
                "time": "09:00",
                "days": ["mon", "tue", "wed"],
                "target": "Bedroom",
                "position": 100,
            },
            {
                "id": "tmr2",
                "time": "sunset -30 min",
                "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
                "target": "Actuator",
                "not_before": "17:00",
                "not_after": "17:29",
                "paused": True,
                "switch": "on",
                "brightness": 28,
            },
        ]

    async def test_refresh_reads_timers_again(self, get_config):
        client, program = await get_program()
        get_config.return_value = FIXTURE.replace('offset="540"', 'offset="600"')
        assert await client.refresh_devices()
        assert program.timers[0]["time"] == "10:00"

    async def test_modify_timer(self, get_config):
        client, program = await get_program()

        async def apply(uid, settings):
            get_config.return_value = FIXTURE.replace('offset="540"', 'offset="600"')
        client.modify_timer = AsyncMock(side_effect=apply)

        await program.modify_timer("tmr1", {"offset": "600"})
        client.modify_timer.assert_called_once_with("tmr1", {
            "mode": "0", "weekDays": "012", "offset": "600",
            "latest": "1439", "earliest": "0",
            "latestEnabled": "1", "earliestEnabled": "1", "paused": "false",
            "key0": "0023", "value0": "0",
        })
        assert program.timers[0]["time"] == "10:00"

    async def test_modify_timer_not_applied(self, get_config):
        get_config.return_value = FIXTURE
        client, program = await get_program()
        client.modify_timer = AsyncMock()
        with pytest.raises(RuntimeError):
            await program.modify_timer("tmr2", {"offset": "0"})
        # Every action of the timer is sent along
        settings = client.modify_timer.call_args[0][1]
        assert (settings["key0"], settings["value0"]) == ("0001", "1")
        assert (settings["key1"], settings["value1"]) == ("0011", "28")
        assert settings["paused"] == "true"

    async def test_modify_unknown_timer(self, get_config):
        get_config.return_value = FIXTURE
        client, program = await get_program()
        client.modify_timer = AsyncMock()
        with pytest.raises(ValueError):
            await program.modify_timer("tmr9", {"offset": "0"})
        client.modify_timer.assert_not_called()
