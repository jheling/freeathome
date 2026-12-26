import pytest
pytestmark = pytest.mark.asyncio

import os
from async_mock import patch, AsyncMock

from fah.pfreeathome import Client
from fah.devices.fah_cover_group import FahCoverGroup
from common import load_fixture, init_client_state

def get_client():
    client = Client()
    client.set_datapoint = AsyncMock()
    client._host = "localhost"
    client.component_path = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))

    return client

def group_update(odp, value):
    """Update telegram for one output of the blind group in the fixture."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<project type="update">
    <devices>
        <device serialNumber="FFFF4001000B" state="modified" commissioningState="ready">
            <channels>
                <channel state="modified" i="ch0000">
                    <inputs/>
                    <outputs>
                        <dataPoint state="modified" i="{odp}" full="false">
                            <value>{value}</value>
                        </dataPoint>
                    </outputs>
                    <parameters/>
                    <scenes/>
                </channel>
            </channels>
        </device>
    </devices>
</project>"""

@pytest.fixture(autouse=True)
def mock_init():
    with patch("fah.pfreeathome.Client.__init__", init_client_state):
        yield

@pytest.fixture(autouse=True)
def mock_roomnames():
    with patch("fah.pfreeathome.get_room_names", return_value={"01":{"03":"room1"}}):
        yield

@patch("fah.pfreeathome.Client.get_config", return_value=load_fixture("4001_blind_group.xml"))
class TestCoverGroup:
    async def test_cover_group(self, _):
        client = get_client()
        await client.find_devices(False)

        devices = client.get_devices("cover")
        assert len(devices) == 1
        group = devices[0]
        assert isinstance(group, FahCoverGroup)
        assert group.lookup_key == "FFFF4001000B/ch0000"
        assert group.name == "Raffstore-Gruppe [EG]"
        assert group.device_class() is None

        # The SysAP reports 0.571429 % closed for the whole group
        assert group.position == "100"
        assert group.tilt_position == "100"
        assert group.state == "0"

        assert group.supports_stop() == True
        assert group.supports_position() == True
        assert group.supports_tilt_position() == True
        assert group.supports_forced_position() == False

        # Commands go to the outputs of the group, not to its inputs
        await group.open_cover()
        client.set_datapoint.assert_called_once_with("FFFF4001000B", "ch0000", "odp0003", "0")

        client.set_datapoint.reset_mock()
        await group.close_cover()
        client.set_datapoint.assert_called_once_with("FFFF4001000B", "ch0000", "odp0003", "1")

        client.set_datapoint.reset_mock()
        await group.set_cover_position(41)
        client.set_datapoint.assert_called_once_with("FFFF4001000B", "ch0000", "odp0005", "59")

        client.set_datapoint.reset_mock()
        await group.set_cover_tilt_position(30)
        client.set_datapoint.assert_called_once_with("FFFF4001000B", "ch0000", "odp0006", "70")

        # Status comes from the combined state the SysAP publishes
        await client.update_devices(group_update("odp0000", "3"))
        assert group.is_cover_closing() == True

        client.set_datapoint.reset_mock()
        await group.stop_cover()
        client.set_datapoint.assert_called_once_with("FFFF4001000B", "ch0000", "odp0004", "1")

        await client.update_devices(group_update("odp0001", "100"))
        await client.update_devices(group_update("odp0002", "40"))
        await client.update_devices(group_update("odp0000", "0"))
        assert group.is_cover_closing() == False
        assert group.is_cover_closed() == True
        assert group.get_cover_position() == 0
        assert group.get_cover_tilt_position() == 60

        await client.update_devices(group_update("odp0000", "2"))
        assert group.is_cover_opening() == True

    async def test_stop_before_position(self, _):
        """The last average position can arrive after the stop, see issue 279."""
        client = get_client()
        await client.find_devices(False)
        group = client.get_devices("cover")[0]
        reported = []

        async def report(device):
            if device.is_cover_opening():
                reported.append("opening")
            elif device.is_cover_closing():
                reported.append("closing")
            else:
                reported.append("closed" if device.is_cover_closed() else "open")

        group.register_device_updated_cb(report)
        await client.update_devices(group_update("odp0000", "3"))
        await client.update_devices(group_update("odp0001", "57"))
        await client.update_devices(group_update("odp0000", "1"))
        assert group.get_move_state() == "down"
        await client.update_devices(group_update("odp0001", "100"))
        assert reported == ["closing", "closing", "closing", "closed"]
        assert group._hold_task is None


@patch("fah.pfreeathome.Client.get_config", return_value=load_fixture("4001_roller_shutter_group.xml"))
class TestRollerShutterGroup:
    async def test_no_tilt_without_slat_members(self, _):
        """A group of roller shutters has the slat datapoints too, but no member listens on them."""
        client = get_client()
        await client.find_devices(False)

        devices = client.get_devices("cover")
        assert len(devices) == 1
        group = devices[0]
        assert isinstance(group, FahCoverGroup)
        assert group.name == "Rolladen Gruppe"

        assert group.supports_stop() == True
        assert group.supports_position() == True
        assert group.supports_tilt_position() == False
        assert group.get_cover_tilt_position() is None

        await group.set_cover_tilt_position(30)
        client.set_datapoint.assert_not_called()
