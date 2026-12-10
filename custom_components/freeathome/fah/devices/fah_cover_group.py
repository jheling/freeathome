import logging

from .fah_cover import FahCover
from ..const import (
        FUNCTION_IDS_BLIND_GROUP,
        PID_MOVE_UP_DOWN,
        PID_ADJUST_UP_DOWN,
        PID_SET_ABSOLUTE_POSITION_BLINDS,
        PID_SET_ABSOLUTE_POSITION_SLATS,
        PID_SYSAP_INFO_MOVE_UP_DOWN,
        PID_SYSAP_INFO_ABSOLUTE_POSITION_BLINDS,
        PID_SYSAP_INFO_ABSOLUTE_POSITION_SLATS,
    )

LOG = logging.getLogger(__name__)

class FahCoverGroup(FahCover):
    """ Free@home blind group
    A group channel is the mirror image of a blind actuator: the commands are
    outputs, because the group sends them to its members, and the members
    report back on the inputs. The SysAP publishes the combined state of the
    group on its own outputs (0x0125 to 0x0127), like 0x0105 for light groups.
    """

    def pairing_ids(function_id=None):
        if function_id in FUNCTION_IDS_BLIND_GROUP:
            return {
                    "outputs": [
                        PID_MOVE_UP_DOWN,
                        PID_ADJUST_UP_DOWN,
                        PID_SET_ABSOLUTE_POSITION_BLINDS,
                        PID_SET_ABSOLUTE_POSITION_SLATS,
                        PID_SYSAP_INFO_MOVE_UP_DOWN,
                        PID_SYSAP_INFO_ABSOLUTE_POSITION_BLINDS,
                        PID_SYSAP_INFO_ABSOLUTE_POSITION_SLATS,
                        ]
                    }

    def device_class(self):
        """ A group can mix shutters and blinds """
        return None

    def update_datapoint(self, dp, value):
        """Receive updated datapoint."""
        if self._datapoints.get(PID_SYSAP_INFO_MOVE_UP_DOWN) == dp:
            self.state = value
            LOG.info("cover group %s (%s) dp %s state %s", self.name, self.lookup_key, dp, self.state)

        elif self._datapoints.get(PID_SYSAP_INFO_ABSOLUTE_POSITION_BLINDS) == dp:
            self.position = str(abs(100 - int(float(value))))
            LOG.info("cover group %s (%s) dp %s position %s", self.name, self.lookup_key, dp, value)

        elif self._datapoints.get(PID_SYSAP_INFO_ABSOLUTE_POSITION_SLATS) == dp:
            self.tilt_position = str(abs(100 - int(float(value))))
            LOG.info("cover group %s (%s) dp %s tilt position %s", self.name, self.lookup_key, dp, value)

        else:
            LOG.info("cover group %s (%s) unknown dp %s value %s", self.name, self.lookup_key, dp, value)
