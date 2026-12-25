import asyncio
import logging

from .fah_device import FahDevice
from ..const import (
        FUNCTION_IDS_AWNING_ACTUATOR,
        FUNCTION_IDS_ATTIC_WINDOW_ACTUATOR,
        FUNCTION_IDS_BLIND_ACTUATOR,
        FUNCTION_IDS_SHUTTER_ACTUATOR,
        PID_MOVE_UP_DOWN,
        PID_ADJUST_UP_DOWN,
        PID_SET_ABSOLUTE_POSITION_BLINDS,
        PID_SET_ABSOLUTE_POSITION_SLATS,
        PID_FORCE_POSITION_BLIND,
        PID_INFO_MOVE_UP_DOWN,
        PID_CURRENT_ABSOLUTE_POSITION_BLINDS_PERCENTAGE,
        PID_CURRENT_ABSOLUTE_POSITION_SLATS_PERCENTAGE,
        PID_FORCE_POSITION_INFO,
    )

FORCE_POSITION_COMMANDS = {
        "none": "1",
        "open": "2",
        "closed": "3",
        }


FORCE_POSITION_STATES = {
        "0": "none",
        "2": "open",
        "3": "closed",
        }

# PID_INFO_MOVE_UP_DOWN (0x0120): distinguishes the last end/stop direction (up/down)
# from an ongoing movement (opening/closing). Exposed so that lost position telegrams
# (0x0121) can be detected, e.g. after many covers moved at once.
MOVE_STATES = {
        "0": "up",
        "1": "down",
        "2": "opening",
        "3": "closing",
        }

# Raw move states of a cover in motion, and the end position of each direction
END_POSITIONS = {
        "2": 100,
        "3": 0,
        }

# The actuator sends "stopped" (0x0120) and the new position (0x0121) as two
# datapoints, and the position often arrives later. Until then the old position
# is still set, and the cover would briefly report the opposite end state. So the
# movement is reported until the position is there, but at most this many seconds,
# because a position telegram can get lost.
POSITION_TIMEOUT = 5

LOG = logging.getLogger(__name__)

class FahCover(FahDevice):
    """ Free@Home cover device
    In freeathome the value 100 indicates that the cover is fully closed
    In home assistant the value 100 indicates that the cover is fully open
    """
    state = None
    position = None
    tilt_position = None
    forced_position = None

    # Set while the cover has stopped but its new position is still missing
    _held_state = None
    _hold_task = None
    # What the current update contained, evaluated in after_update()
    _stopped_from = None
    _position_received = False

    def pairing_ids(function_id=None):
        if function_id in FUNCTION_IDS_BLIND_ACTUATOR or \
                function_id in FUNCTION_IDS_ATTIC_WINDOW_ACTUATOR or \
                function_id in FUNCTION_IDS_AWNING_ACTUATOR:
            return {
                    "inputs": [
                        PID_MOVE_UP_DOWN,
                        PID_ADJUST_UP_DOWN,
                        PID_SET_ABSOLUTE_POSITION_BLINDS,
                        PID_FORCE_POSITION_BLIND,
                        ],
                    "outputs": [
                        PID_INFO_MOVE_UP_DOWN,
                        PID_CURRENT_ABSOLUTE_POSITION_BLINDS_PERCENTAGE,
                        PID_FORCE_POSITION_INFO,
                        ]
                    }
        elif function_id in FUNCTION_IDS_SHUTTER_ACTUATOR:
            return {
                    "inputs": [
                        PID_MOVE_UP_DOWN,
                        PID_ADJUST_UP_DOWN,
                        PID_SET_ABSOLUTE_POSITION_BLINDS,
                        PID_SET_ABSOLUTE_POSITION_SLATS,
                        PID_FORCE_POSITION_BLIND,
                        ],
                    "outputs": [
                        PID_INFO_MOVE_UP_DOWN,
                        PID_CURRENT_ABSOLUTE_POSITION_BLINDS_PERCENTAGE,
                        PID_CURRENT_ABSOLUTE_POSITION_SLATS_PERCENTAGE,
                        PID_FORCE_POSITION_INFO,
                        ]
                    }

    def is_cover_closed(self):
        """ Return if the cover is closed   """
        if self.supports_position():
            return int(self.position) == 0

        return None

    def is_cover_opening(self):
        """ Return is the cover is opening   """
        return (self._held_state or self.state) == '2'

    def is_cover_closing(self):
        """ Return if the cover is closing   """
        return (self._held_state or self.state) == '3'

    def get_cover_position(self):
        """ Return the cover position """
        if self.supports_position():
            return int(self.position)

    def get_cover_tilt_position(self):
        """ Return the cover position """
        if self.supports_tilt_position():
            return int(self.tilt_position)

    def get_forced_cover_position(self):
        """Return forced cover position."""
        if self.supports_forced_position():
            return FORCE_POSITION_STATES.get(self.forced_position)

    def get_move_state(self):
        """Return decoded PID_INFO_MOVE_UP_DOWN state (up/down/opening/closing)."""
        return MOVE_STATES.get(self.state)

    async def set_cover_position(self, position):
        """ Set the cover position  """
        if PID_SET_ABSOLUTE_POSITION_BLINDS in self._datapoints:
            dp = self._datapoints[PID_SET_ABSOLUTE_POSITION_BLINDS]
            await self.client.set_datapoint(self.serialnumber, self.channel_id, dp, str(abs(100 - position)))

    async def set_cover_tilt_position(self, tilt_position):
        """ Set the cover tilt position  """
        if PID_SET_ABSOLUTE_POSITION_SLATS in self._datapoints:
            dp = self._datapoints[PID_SET_ABSOLUTE_POSITION_SLATS]
            await self.client.set_datapoint(self.serialnumber, self.channel_id, dp, str(abs(100 - tilt_position)))

    async def set_forced_cover_position(self, forced_position):
        """Set forced cover position."""
        if PID_FORCE_POSITION_BLIND in self._datapoints:
            dp = self._datapoints[PID_FORCE_POSITION_BLIND]
            if forced_position in FORCE_POSITION_COMMANDS:
                await self.client.set_datapoint(self.serialnumber, self.channel_id, dp, FORCE_POSITION_COMMANDS[forced_position])


    async def open_cover(self):
        """ Open the cover   """
        dp = self._datapoints[PID_MOVE_UP_DOWN]
        await self.client.set_datapoint(self.serialnumber, self.channel_id, dp, '0')

    async def close_cover(self):
        """ Close the cover   """
        dp = self._datapoints[PID_MOVE_UP_DOWN]
        await self.client.set_datapoint(self.serialnumber, self.channel_id, dp, '1')

    async def stop_cover(self):
        """ Stop the cover, only if it is moving """
        if PID_ADJUST_UP_DOWN in self._datapoints:
            if (self.state == '2') or (self.state == '3'):
                dp = self._datapoints[PID_ADJUST_UP_DOWN]
                await self.client.set_datapoint(self.serialnumber, self.channel_id, dp, '1')

    def supports_position(self):
        """ Returns true if cover supports position """
        return PID_SET_ABSOLUTE_POSITION_BLINDS in self._datapoints

    def supports_tilt_position(self):
        """ Returns true if cover supports tilt position """
        return PID_SET_ABSOLUTE_POSITION_SLATS in self._datapoints

    def supports_stop(self):
        """ Returns true if cover supports stop """
        return PID_ADJUST_UP_DOWN in self._datapoints

    def supports_forced_position(self):
        """ Returns true if cover supports force position """
        return PID_FORCE_POSITION_BLIND in self._datapoints

    def device_class(self):
        """ Returns device class as string """
        if self._function_id in FUNCTION_IDS_ATTIC_WINDOW_ACTUATOR:
            return "window"
        elif self._function_id in FUNCTION_IDS_AWNING_ACTUATOR:
            return "awning"
        elif self._function_id in FUNCTION_IDS_SHUTTER_ACTUATOR:
            return "shutter"
        else:
            return None

    def _set_state(self, value):
        """Store the raw move state, and remember a stop until after_update()."""
        if self.state in END_POSITIONS and value not in END_POSITIONS:
            self._stopped_from = self.state
        self.state = value

    def _set_position(self, value):
        """Store the position, converted to the Home Assistant direction."""
        self.position = str(abs(100 - int(float(value))))
        self._position_received = True

    def _release_hold(self):
        """Report the actual state again."""
        self._held_state = None
        if self._hold_task is not None:
            self._hold_task.cancel()
            self._hold_task = None

    async def _release_hold_after_timeout(self):
        """Stop waiting for a position that never arrived."""
        await asyncio.sleep(POSITION_TIMEOUT)
        LOG.debug("cover device %s (%s) no position received after stop", self.name, self.lookup_key)
        self._hold_task = None
        self._held_state = None
        await super().after_update()

    async def after_update(self):
        """Hold the movement if the cover stopped without a new position."""
        if self._position_received or self.state in END_POSITIONS:
            self._release_hold()
        elif self._stopped_from is not None and self.supports_position() and \
                self.position is not None and int(self.position) != END_POSITIONS[self._stopped_from]:
            self._release_hold()
            self._held_state = self._stopped_from
            self._hold_task = asyncio.create_task(self._release_hold_after_timeout())

        self._stopped_from = None
        self._position_received = False
        await super().after_update()

    def update_datapoint(self, dp, value):
        """Receive updated datapoint."""
        if self._datapoints.get(PID_INFO_MOVE_UP_DOWN) == dp:
            self._set_state(value)
            LOG.info("cover device %s (%s) dp %s state %s", self.name, self.lookup_key, dp, self.state)

        elif self._datapoints.get(PID_CURRENT_ABSOLUTE_POSITION_BLINDS_PERCENTAGE) == dp:
            self._set_position(value)
            LOG.info("cover device %s (%s) dp %s position %s", self.name, self.lookup_key, dp, value)

        elif self._datapoints.get(PID_CURRENT_ABSOLUTE_POSITION_SLATS_PERCENTAGE) == dp:
            self.tilt_position = str(abs(100 - int(float(value))))
            LOG.info("cover device %s (%s) dp %s tilt position %s", self.name, self.lookup_key, dp, value)

        elif self._datapoints.get(PID_FORCE_POSITION_INFO) == dp:
            self.forced_position = value
            LOG.info("cover device %s (%s) dp %s forced position %s", self.name, self.lookup_key, dp, value)

        else:
            LOG.info("cover device %s (%s) unknown dp %s value %s", self.name, self.lookup_key, dp, value)

    def update_parameter(self, param, value):
        LOG.debug("Not yet implemented")
