import pytest
pytestmark = pytest.mark.asyncio

import asyncio
import os
import logging
from async_mock import call, patch, AsyncMock

from fah.pfreeathome import Client
from common import load_fixture, init_client_state

LOG = logging.getLogger(__name__)

def get_client():
    client = Client()
    client.set_datapoint = AsyncMock()
    client._host = "localhost"
    client.component_path = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))

    return client

@pytest.fixture(autouse=True)
def mock_init():
    with patch("fah.pfreeathome.Client.__init__", init_client_state):
        yield

@pytest.fixture(autouse=True)
def mock_roomnames():
    with patch("fah.pfreeathome.get_room_names", return_value={"00":{"00":"room1", "01":"room2"}}):
        yield

@patch("fah.pfreeathome.Client.get_config", return_value=load_fixture("1013_blind_sensor_actuator_1gang.xml"))
class TestCover:
    async def test_cover(self, _):
        client = get_client()
        await client.find_devices(True)

        devices = client.get_devices("cover")
        assert len(client.get_devices("cover")) == 1
        cover = next((el for el in devices if el.lookup_key == "ABB700D12345/ch0003"))

        # Test attributes
        assert cover.name == "Gäste-WC (room1)"
        assert cover.serialnumber == "ABB700D12345"
        assert cover.channel_id == "ch0003"
        assert cover.device_info["identifiers"] == {("freeathome", "ABB700D12345")}
        assert cover.device_info["name"] == "Sensor/ Jalousieaktor 1/1-fach (ABB700D12345)"
        assert cover.device_info["model"] == "Sensor/ Jalousieaktor 1/1-fach"
        assert cover.device_info["sw_version"] == "2.1366"

        # TODO: Convert to int, make this a getter
        # TODO: This should return 73, reverse values in component
        assert cover.position == "27"
        assert cover.tilt_position == None
        assert cover.get_forced_cover_position() == "none"
        assert cover.state == "1"
        assert cover.is_cover_closed() == False
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == False

        assert cover.supports_position() == True
        assert cover.supports_tilt_position() == False
        assert cover.supports_forced_position() == True

        # Test datapoints
        await cover.open_cover()
        client.set_datapoint.assert_called_once_with("ABB700D12345", "ch0003", "idp0000", "0")

        client.set_datapoint.reset_mock()
        await cover.close_cover()
        client.set_datapoint.assert_called_once_with("ABB700D12345", "ch0003", "idp0000", "1")

        client.set_datapoint.reset_mock()
        # Simulate cover moving
        cover.state = '2'
        await cover.stop_cover()
        client.set_datapoint.assert_called_once_with("ABB700D12345", "ch0003", "idp0001", "1")

        client.set_datapoint.reset_mock()
        await cover.set_cover_position(41)
        # TODO: This should set 41, reverse in component
        client.set_datapoint.assert_called_once_with("ABB700D12345", "ch0003", "idp0002", "59")

        client.set_datapoint.reset_mock()
        await cover.set_forced_cover_position("none")
        client.set_datapoint.assert_called_once_with("ABB700D12345", "ch0003", "idp0004", "1")

        # Status updates
        await client.update_devices(load_fixture("1013_update_closing.xml"))
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == True
        assert cover.get_move_state() == "closing"

        await client.update_devices(load_fixture("1013_update_closed.xml"))
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == False
        assert cover.is_cover_closed() == True
        assert cover.get_move_state() == "down"
        # TODO: This should return 100, reverse values in component
        assert cover.position == "0"

        await client.update_devices(load_fixture("1013_update_opening.xml"))
        assert cover.is_cover_opening() == True
        assert cover.is_cover_closing() == False
        assert cover.get_move_state() == "opening"

        await client.update_devices(load_fixture("1013_update_open.xml"))
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == False
        assert cover.is_cover_closed() == False
        assert cover.get_move_state() == "up"
        # TODO: This should return 64, reverse values in component
        assert cover.position == "36"

        # refresh_devices() applies the getAll XML to covers without a reconnect
        client.get_config = AsyncMock(return_value=load_fixture("1013_update_closed.xml"))
        assert await client.refresh_devices() is True
        client.get_config.assert_awaited_once_with(timeout=45)
        assert cover.get_move_state() == "down"
        assert cover.is_cover_closed() == True

        # Restore the previous state for the remaining steps
        await client.update_devices(load_fixture("1013_update_open.xml"))
        assert cover.get_move_state() == "up"
        assert cover.position == "36"

        await client.update_devices(load_fixture("1013_update_force_opening.xml"))
        assert cover.is_cover_opening() == True
        assert cover.is_cover_closing() == False
        assert cover.is_cover_closed() == False
        assert cover.get_forced_cover_position() == "open"

        await client.update_devices(load_fixture("1013_update_force_open_disabled.xml"))
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == True
        assert cover.is_cover_closed() == False
        assert cover.get_forced_cover_position() == "none"


    async def test_light_no_room_name(self, _):
        client = get_client()
        await client.find_devices(False)
        devices = client.get_devices("cover")
        cover = next((el for el in devices if el.lookup_key == "ABB700D12345/ch0003"))

        assert cover.name == "Gäste-WC"


@patch("fah.pfreeathome.Client.get_config", return_value=load_fixture("0109_cover_without_set_position.xml"))
class TestCoverWithoutSetPosition:
    async def test_cover_without_set_position(self, _):
        client = get_client()
        await client.find_devices(False)

        devices = client.get_devices("cover")
        assert len(client.get_devices("cover")) == 1
        cover = next((el for el in devices if el.lookup_key == "ABB5000ABCDE/ch0000"))

        # Test attributes
        assert cover.name == "Cover"
        assert cover.serialnumber == "ABB5000ABCDE"
        assert cover.channel_id == "ch0000"
        assert cover.device_info["identifiers"] == {("freeathome", "ABB5000ABCDE")}
        assert cover.device_info["name"] == "2CSYE1105 (ABB5000ABCDE)"
        assert cover.device_info["model"] == "2CSYE1105"
        assert cover.device_info["sw_version"] == "1.51"

        assert cover.position == None
        assert cover.forced_position == None
        assert cover.state == "1"
        assert cover.is_cover_closed() == None
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == False

        assert cover.supports_position() == False
        assert cover.supports_tilt_position() == False
        assert cover.supports_forced_position() == False

        # Test datapoints
        await cover.open_cover()
        client.set_datapoint.assert_called_once_with("ABB5000ABCDE", "ch0000", "idp0000", "0")

        client.set_datapoint.reset_mock()
        await cover.close_cover()
        client.set_datapoint.assert_called_once_with("ABB5000ABCDE", "ch0000", "idp0000", "1")

        client.set_datapoint.reset_mock()
        # Simulate cover moving
        cover.state = '2'
        await cover.stop_cover()
        client.set_datapoint.assert_called_once_with("ABB5000ABCDE", "ch0000", "idp0001", "1")

        # Status updates
        await client.update_devices(load_fixture("0109_update_closing.xml"))
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == True
        assert cover.is_cover_closed() == None

        await client.update_devices(load_fixture("0109_update_closed.xml"))
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == False
        assert cover.is_cover_closed() == None

        await client.update_devices(load_fixture("0109_update_opening.xml"))
        assert cover.is_cover_opening() == True
        assert cover.is_cover_closing() == False
        assert cover.is_cover_closed() == None

        await client.update_devices(load_fixture("0109_update_open.xml"))
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == False
        assert cover.is_cover_closed() == None

@patch("fah.pfreeathome.Client.get_config", return_value=load_fixture("1013_shutter_sensor_actuator_1gang.xml"))
class TestShutter:
    async def test_cover(self, _):
        client = get_client()
        await client.find_devices(True)

        devices = client.get_devices("cover")
        assert len(client.get_devices("cover")) == 1
        cover = next((el for el in devices if el.lookup_key == "ABB700D12345/ch0003"))

        # Test attributes
        assert cover.name == "Gäste-WC (room1)"
        assert cover.serialnumber == "ABB700D12345"
        assert cover.channel_id == "ch0003"
        assert cover.device_info["identifiers"] == {("freeathome", "ABB700D12345")}
        assert cover.device_info["name"] == "Sensor/ Jalousieaktor 1/1-fach (ABB700D12345)"
        assert cover.device_info["model"] == "Sensor/ Jalousieaktor 1/1-fach"
        assert cover.device_info["sw_version"] == "2.1366"

        # TODO: Convert to int, make this a getter
        # TODO: This should return 73, reverse values in component
        assert cover.position == "27"
        assert cover.tilt_position == "28"
        assert cover.get_forced_cover_position() == "none"
        assert cover.state == "1"
        assert cover.is_cover_closed() == False
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == False

        assert cover.supports_position() == True
        assert cover.supports_tilt_position() == True
        assert cover.supports_forced_position() == True

        # Test datapoints
        await cover.open_cover()
        client.set_datapoint.assert_called_once_with("ABB700D12345", "ch0003", "idp0000", "0")

        client.set_datapoint.reset_mock()
        await cover.close_cover()
        client.set_datapoint.assert_called_once_with("ABB700D12345", "ch0003", "idp0000", "1")

        client.set_datapoint.reset_mock()
        # Simulate cover moving
        cover.state = '2'
        await cover.stop_cover()
        client.set_datapoint.assert_called_once_with("ABB700D12345", "ch0003", "idp0001", "1")

        client.set_datapoint.reset_mock()
        await cover.set_cover_position(41)
        # TODO: This should set 41, reverse in component
        client.set_datapoint.assert_called_once_with("ABB700D12345", "ch0003", "idp0002", "59")

        client.set_datapoint.reset_mock()
        await cover.set_cover_tilt_position(34)
        # TODO: This should set 41, reverse in component
        client.set_datapoint.assert_called_once_with("ABB700D12345", "ch0003", "idp0003", "66")

        client.set_datapoint.reset_mock()
        await cover.set_forced_cover_position("none")
        client.set_datapoint.assert_called_once_with("ABB700D12345", "ch0003", "idp0004", "1")

        # Status updates
        await client.update_devices(load_fixture("1013_update_closing.xml"))
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == True
        assert cover.get_move_state() == "closing"

        await client.update_devices(load_fixture("1013_update_closed.xml"))
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == False
        assert cover.is_cover_closed() == True
        assert cover.get_move_state() == "down"
        # TODO: This should return 100, reverse values in component
        assert cover.position == "0"

        await client.update_devices(load_fixture("1013_update_opening.xml"))
        assert cover.is_cover_opening() == True
        assert cover.is_cover_closing() == False
        assert cover.get_move_state() == "opening"

        await client.update_devices(load_fixture("1013_update_open.xml"))
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == False
        assert cover.is_cover_closed() == False
        assert cover.get_move_state() == "up"
        # TODO: This should return 64, reverse values in component
        assert cover.position == "36"

        # refresh_devices() applies the getAll XML to covers without a reconnect
        client.get_config = AsyncMock(return_value=load_fixture("1013_update_closed.xml"))
        assert await client.refresh_devices() is True
        client.get_config.assert_awaited_once_with(timeout=45)
        assert cover.get_move_state() == "down"
        assert cover.is_cover_closed() == True

        # Restore the previous state for the remaining steps
        await client.update_devices(load_fixture("1013_update_open.xml"))
        assert cover.get_move_state() == "up"
        assert cover.position == "36"

        await client.update_devices(load_fixture("1013_update_tilt_open.xml"))
        assert cover.position == "36"
        # TODO: This should return 0, reverse values in component
        assert cover.tilt_position == "100"

        await client.update_devices(load_fixture("1013_update_tilt_closed.xml"))
        assert cover.position == "36"
        # TODO: This should return 100, reverse values in component
        assert cover.tilt_position == "0"

        await client.update_devices(load_fixture("1013_update_force_opening.xml"))
        assert cover.is_cover_opening() == True
        assert cover.is_cover_closing() == False
        assert cover.is_cover_closed() == False
        assert cover.get_forced_cover_position() == "open"

        await client.update_devices(load_fixture("1013_update_force_open_disabled.xml"))
        assert cover.is_cover_opening() == False
        assert cover.is_cover_closing() == True
        assert cover.is_cover_closed() == False
        assert cover.get_forced_cover_position() == "none"


def cover_update(**datapoints):
    """Build an update that contains only the given output datapoints."""
    values = "".join(
        f'<dataPoint i="{dp}"><value>{value}</value></dataPoint>' for dp, value in datapoints.items())
    return ('<project><devices><device serialNumber="ABB700D12345"><channels><channel i="ch0003">'
            f'<outputs>{values}</outputs></channel></channels></device></devices></project>')


@patch("fah.pfreeathome.Client.get_config", return_value=load_fixture("1013_blind_sensor_actuator_1gang.xml"))
class TestCoverEndState:
    """The stop (odp0000) and the new position (odp0001) arrive separately, see issue 279."""

    async def get_cover(self, position):
        """Return a stopped cover and the list of states it reports from now on."""
        client = get_client()
        await client.find_devices(True)
        cover = next(iter(client.get_devices("cover")))
        await client.update_devices(cover_update(odp0000="0", odp0001=position))
        reported = []

        async def report(device):
            if device.is_cover_opening():
                reported.append("opening")
            elif device.is_cover_closing():
                reported.append("closing")
            else:
                reported.append("closed" if device.is_cover_closed() else "open")

        cover.register_device_updated_cb(report)
        return client, cover, reported

    # free@home counts the other way round: 100 is closed, 0 is open
    @pytest.mark.parametrize("start, moving, stopped, end, expected", [
        ("100", "2", "0", "0", ["opening", "opening", "open"]),
        ("0", "3", "1", "100", ["closing", "closing", "closed"]),
        ("50", "3", "1", "100", ["closing", "closing", "closed"]),
        ("100", "2", "0", "60", ["opening", "opening", "open"]),
    ])
    async def test_stop_before_position(self, _, start, moving, stopped, end, expected):
        client, cover, reported = await self.get_cover(start)
        await client.update_devices(cover_update(odp0000=moving))
        await client.update_devices(cover_update(odp0000=stopped))
        # The raw state is not held back
        assert cover.get_move_state() == {"0": "up", "1": "down"}[stopped]
        await client.update_devices(cover_update(odp0001=end))
        assert reported == expected
        assert cover._hold_task is None

    async def test_position_with_or_before_stop(self, _):
        client, cover, reported = await self.get_cover("100")
        await client.update_devices(cover_update(odp0000="2"))
        await client.update_devices(cover_update(odp0001="60", odp0000="0"))
        await client.update_devices(cover_update(odp0000="3"))
        await client.update_devices(cover_update(odp0001="100"))
        await client.update_devices(cover_update(odp0000="1"))
        assert reported == ["opening", "open", "closing", "closing", "closed"]
        assert cover._hold_task is None

    async def test_lost_position(self, _):
        client, cover, reported = await self.get_cover("0")
        with patch("fah.devices.fah_cover.POSITION_TIMEOUT", 0.01):
            await client.update_devices(cover_update(odp0000="3"))
            await client.update_devices(cover_update(odp0000="1"))
            await asyncio.sleep(0.05)
        assert reported == ["closing", "closing", "open"]
        assert cover._hold_task is None

    async def test_new_movement_while_waiting(self, _):
        client, cover, reported = await self.get_cover("0")
        with patch("fah.devices.fah_cover.POSITION_TIMEOUT", 0.01):
            await client.update_devices(cover_update(odp0000="3"))
            await client.update_devices(cover_update(odp0000="1"))
            await client.update_devices(cover_update(odp0000="2"))
            await asyncio.sleep(0.05)
        # The timeout of the first movement must not report anything any more
        assert reported == ["closing", "closing", "opening"]
        assert cover._hold_task is None
