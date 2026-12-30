import asyncio
import logging

from .fah_device import FahDevice
from ..const import (
        FUNCTION_IDS_SCENE,
        PID_SCENE_CONTROL,
    )

LOG = logging.getLogger(__name__)

class FahLightScene(FahDevice):
    """ Free@home scene   """

    def pairing_ids(function_id=None):
        if function_id in FUNCTION_IDS_SCENE:
            return {
                    "inputs": [],
                    "outputs": [
                        PID_SCENE_CONTROL,
                        ]
                    }

    async def activate(self):
        """ Activate the scene   """
        dp = self._datapoints[PID_SCENE_CONTROL]
        await self.client.set_datapoint(self.serialnumber, self.channel_id, dp, '1')

    def update_datapoint(self, dp, value):
        """Receive updated datapoint."""
        if self._datapoints.get(PID_SCENE_CONTROL) == dp:
            self.state = value
            LOG.info("scene %s (%s) dp %s state %s", self.name, self.lookup_key, dp, value)

        else:
            LOG.info("scene %s (%s) unknown dp %s value %s", self.name, self.lookup_key, dp, value)
            
    def update_parameter(self, param, value):
        LOG.debug("Not yet implemented")