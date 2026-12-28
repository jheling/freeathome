"""Devices that represent lights"""
import asyncio
import logging
import re

from .fah_device import FahDevice
from ..const import (
    FUNCTION_IDS_SWITCHING_ACTUATOR,
    FUNCTION_IDS_DIMMING_ACTUATOR,
    FUNCTION_IDS_COLOR_ACTUATOR,
    FUNCTION_IDS_COLOR_TEMP_ACTUATOR,
    PID_SWITCH_ON_OFF,
    PID_ABSOLUTE_SET_VALUE,
    PID_RELATIVE_SET_VALUE,
    PID_INFO_ON_OFF,
    PID_INFO_ACTUAL_DIMMING_VALUE,
    PID_COLOR_TEMPERATURE,
    PID_INFO_COLOR_TEMPERATURE,
    PID_HSV,
    PID_INFO_HSV,
    PID_RGB,
    PID_INFO_RGB,
    PID_COLOR,
    PID_SATURATION,
    PAR_MAXIMUM_COLOR_TEMPERATURE,
    PAR_MINIMUM_COLOR_TEMPERATURE,
    )

LOG = logging.getLogger(__name__)

# Relative Set Value (KNX DPT 3.007): bit 3 is the direction, bits 0-2 the step.
# Step 1 is the full range, step 0 stops a running dimming movement.
RELATIVE_DIMMING_UP = '9'
RELATIVE_DIMMING_DOWN = '1'
RELATIVE_DIMMING_STOP = '0'

class FahLight(FahDevice):
    """ Free@Home light object   """
    state = None
    brightness = None
    color_temp = None 
    rgb_color = None
    max_color_temp = None
    min_color_temp = None


    def __init__(self, client, device_info, serialnumber, channel_id, function_id, name, datapoints={}, parameters={}, device_updated_cb=None):
        # Determine minimum and maximum value for color temperature
        if PID_COLOR_TEMPERATURE in datapoints:
            if PAR_MAXIMUM_COLOR_TEMPERATURE in parameters:
                self.max_color_temp = parameters[PAR_MAXIMUM_COLOR_TEMPERATURE]
            if PAR_MINIMUM_COLOR_TEMPERATURE in parameters:
                self.min_color_temp = parameters[PAR_MINIMUM_COLOR_TEMPERATURE]    

        FahDevice.__init__(self, client, device_info, serialnumber, channel_id, function_id, name, datapoints=datapoints, parameters=parameters, device_updated_cb=device_updated_cb)


    def pairing_ids(function_id=None, switch_as_x=False):

        if function_id in FUNCTION_IDS_COLOR_ACTUATOR:
            return {
                    "inputs": [
                        PID_SWITCH_ON_OFF,
                        PID_ABSOLUTE_SET_VALUE,
                        PID_RGB,
                        ],
                    "outputs": [
                        PID_INFO_ON_OFF,
                        PID_INFO_ACTUAL_DIMMING_VALUE,
                        PID_INFO_RGB,
                        ]
            }

        if function_id in FUNCTION_IDS_COLOR_TEMP_ACTUATOR:
            return {
                    "inputs": [
                        PID_SWITCH_ON_OFF,
                        PID_ABSOLUTE_SET_VALUE,
                        PID_COLOR_TEMPERATURE,                        
                        ],
                    "outputs": [
                        PID_INFO_ON_OFF,
                        PID_INFO_ACTUAL_DIMMING_VALUE,
                        PID_INFO_COLOR_TEMPERATURE,
                        ]
            }            

        if function_id in FUNCTION_IDS_DIMMING_ACTUATOR:
            return {
                    "inputs": [
                        PID_SWITCH_ON_OFF,
                        PID_ABSOLUTE_SET_VALUE,
                        PID_RELATIVE_SET_VALUE,
                        ],
                    "outputs": [
                        PID_INFO_ON_OFF,
                        PID_INFO_ACTUAL_DIMMING_VALUE,
                        ]
                    }
        # If switch_as_x is False, we want to treat the switching actuator as a light
        elif function_id in FUNCTION_IDS_SWITCHING_ACTUATOR and not switch_as_x:
            return {
                    "inputs": [
                        PID_SWITCH_ON_OFF,
                        ],
                    "outputs": [
                        PID_INFO_ON_OFF,
                        ]
                    }
        
    def parameter_ids(function_id=None):
        if function_id in FUNCTION_IDS_COLOR_TEMP_ACTUATOR:
            return {
                    "parameters": [
                        PAR_MAXIMUM_COLOR_TEMPERATURE,
                        PAR_MINIMUM_COLOR_TEMPERATURE,
                        ]
                    }    

    async def turn_on(self):
        """ Turn the light on   """
        oldstate = self.state
        if self.state == False:
            await self.client.set_datapoint(self.serialnumber, self.channel_id, self._datapoints[PID_SWITCH_ON_OFF], '1')
            self.state = True

        if self.is_dimmer() \
                and ((oldstate != self.state and int(self.brightness) > 0) or (oldstate == self.state)):
            await self.client.set_datapoint(self.serialnumber, self.channel_id, self._datapoints[PID_ABSOLUTE_SET_VALUE], str(self.brightness))

        if self.is_color_temp():
            await self.client.set_datapoint(self.serialnumber, self.channel_id, self._datapoints[PID_COLOR_TEMPERATURE], str(self.color_temp))

        if self.is_rgb():
            # Format RGB for outgoing datapoint. Use CSV "R,G,B" which is accepted by many implementations.
            rgb_val = None
            if isinstance(self.rgb_color, int):
                r = (self.rgb_color >> 16) & 255
                g = (self.rgb_color >> 8) & 255
                b = self.rgb_color & 255
                rgb_val = f"{r},{g},{b}"
            else:
                # fallback to string conversion
                rgb_val = str(self.rgb_color)

            await self.client.set_datapoint(self.serialnumber, self.channel_id, self._datapoints[PID_RGB], rgb_val)

    async def turn_off(self):
        """ Turn the light off   """
        if self.state == True:
            await self.client.set_datapoint(self.serialnumber, self.channel_id, self._datapoints[PID_SWITCH_ON_OFF], '0')
            self.state = False

    async def start_dimming(self, up):
        """ Let the actuator dim up or down until it is stopped or at its limit """
        await self._set_relative_value(RELATIVE_DIMMING_UP if up else RELATIVE_DIMMING_DOWN)

    async def stop_dimming(self):
        """ Stop a running dimming movement """
        await self._set_relative_value(RELATIVE_DIMMING_STOP)

    async def _set_relative_value(self, value):
        if self.supports_relative_dimming():
            await self.client.set_datapoint(self.serialnumber, self.channel_id, self._datapoints[PID_RELATIVE_SET_VALUE], value)

    def set_brightness(self, brightness):
        """ Set the brightness of the light 0 - 100% """
        if self.is_dimmer():
            self.brightness = brightness

    def get_brightness(self):
        """ Return the brightness of the light  """
        return self.brightness

    def set_color_temp(self, color_temp):
        """Set the color temp of the light. Input in Kelvin, internal in 0 - 100 %"""
        if self.is_color_temp():
            if color_temp == self.min_color_temp:
                self.color_temp = 0
            elif color_temp == self.max_color_temp:
                self.color_temp = 100
            else:
                self.color_temp = int( (color_temp - self.min_color_temp ) / (self.max_color_temp - self.min_color_temp ))

    def get_color_temp(self):
        """ Get the color temp internal 0-100% , output in Kelvin """
        if self.color_temp == 0:
            return self.min_color_temp
        elif self.color_temp == 100:
            return self.max_color_temp
        else:
            return int(self.color_temp * (self.max_color_temp - self.min_color_temp) + self.min_color_temp)
    
    def set_rgb_color(self, red, green, blue):
        if self.is_rgb():
            self.rgb_color = (red<<16) + (green<<8) + blue
        
    def get_rgb_color(self): 
        blue =  self.rgb_color & 255
        green = (self.rgb_color >> 8) & 255
        red =   (self.rgb_color >> 16) & 255
        return red, green, blue

    def _parse_rgb_to_int(self, value):
        """Parse various RGB formats to an integer (R<<16 | G<<8 | B).

        Accepts:
        - integer (returned as-is)
        - decimal string (e.g. "16711680")
        - hex string with 0x or # prefix (e.g. "0xFF0000", "#FF0000")
        - plain hex string (e.g. "FF0000")
        - CSV/space/semicolon separated "R,G,B" (e.g. "255,0,0")

        Returns integer on success or None on parse failure.
        """
        if value is None:
            return None

        # Already an int
        if isinstance(value, int):
            return value

        try:
            v = str(value).strip()
        except Exception:
            return None

        if not v:
            return None

        # Hex with 0x prefix
        if v.startswith(('0x', '0X')):
            try:
                return int(v, 16)
            except Exception:
                return None

        # Hex with # prefix
        if v.startswith('#'):
            try:
                return int(v[1:], 16)
            except Exception:
                return None

        # Decimal integer string
        try:
            return int(v)
        except Exception:
            pass

        # CSV / space / semicolon separated R G B
        if any(sep in v for sep in (',', ';')) or re.search(r"\s+", v):
            parts = re.split(r'[,;\s]+', v)
            if len(parts) == 3:
                try:
                    r, g, b = (int(p) for p in parts)
                    return (r << 16) | (g << 8) | b
                except Exception:
                    return None

        # Plain hex (e.g. "FF0000")
        if re.fullmatch(r'[0-9a-fA-F]+', v):
            try:
                return int(v, 16)
            except Exception:
                return None

        return None

    def is_on(self):
        """ Return the state of the light   """
        return self.state

    def is_dimmer(self):
        """Return true if device is a dimmer"""
        return PID_ABSOLUTE_SET_VALUE in self._datapoints

    def supports_relative_dimming(self):
        """Return true if the actuator can dim by itself until it is stopped"""
        return PID_RELATIVE_SET_VALUE in self._datapoints
    
    def is_color_temp(self):
        return PID_COLOR_TEMPERATURE in self._datapoints

    def is_rgb(self):
        return PID_RGB in self._datapoints

    def update_datapoint(self, dp, value):
        """Receive updated datapoint."""
        if PID_INFO_ON_OFF in self._datapoints and self._datapoints[PID_INFO_ON_OFF] == dp:
            self.state = (value == '1')
            LOG.info("light device %s (%s) dp %s state %s", self.name, self.lookup_key, dp, value)

        elif PID_INFO_ACTUAL_DIMMING_VALUE in self._datapoints and self._datapoints[PID_INFO_ACTUAL_DIMMING_VALUE] == dp:
            self.brightness = value
            LOG.info("light device %s (%s) dp %s brightness %s", self.name, self.lookup_key, dp, value)

        elif PID_INFO_COLOR_TEMPERATURE in self._datapoints and self._datapoints[PID_INFO_COLOR_TEMPERATURE] == dp:
            self.color_temp = int(value)
            LOG.info("light device %s (%s) dp %s color temperature %s", self.name, self.lookup_key, dp, value)

        elif PID_INFO_RGB in self._datapoints and self._datapoints[PID_INFO_RGB] == dp:
            parsed = self._parse_rgb_to_int(value)
            if parsed is not None:
                self.rgb_color = int(parsed)
                LOG.info("light device %s (%s) dp %s rgb color %s", self.name, self.lookup_key, dp, value)
            else:
                LOG.warning("light device %s (%s) dp %s unknown rgb format: %s", self.name, self.lookup_key, dp, value)

        elif PID_RELATIVE_SET_VALUE in self._datapoints and self._datapoints[PID_RELATIVE_SET_VALUE] == dp:
            # Only a command, the resulting brightness arrives separately
            LOG.debug("light device %s (%s) dp %s relative dimming %s", self.name, self.lookup_key, dp, value)

        else:
            LOG.info("light device %s (%s) unknown dp %s value %s", self.name, self.lookup_key, dp, value)
            
    def update_parameter(self, param, value):
        LOG.debug("Not yet implemented")
