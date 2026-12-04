''' Support for Free@Home Sensor devices like temperature sensors, lux sensors '''
import logging

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    LIGHT_LUX,
    PERCENTAGE,
    UnitOfSpeed,
    UnitOfTemperature,
)

from homeassistant.components.sensor import SensorEntity

try:
    from homeassistant.const import UnitOfDensity, UnitOfRatio
except ImportError:
    from homeassistant.const import (
        CONCENTRATION_MICROGRAMS_PER_CUBIC_METER,
        CONCENTRATION_PARTS_PER_MILLION,
    )

    CO2_CONCENTRATION_UNIT = CONCENTRATION_PARTS_PER_MILLION
    VOC_CONCENTRATION_UNIT = CONCENTRATION_MICROGRAMS_PER_CUBIC_METER
else:
    CO2_CONCENTRATION_UNIT = UnitOfRatio.PARTS_PER_MILLION
    VOC_CONCENTRATION_UNIT = UnitOfDensity.MICROGRAMS_PER_CUBIC_METER

from .fah.devices.fah_device import FahDevice
from .const import DOMAIN
from .fah_event import (
    DIMMING_STATUS_DEFAULT,
    DIMMING_STATUS_OPTIONS,
    dimming_status_sequence_from_event,
)

SENSOR_TYPES = {
    "temperature": [
        "Temperature",
        UnitOfTemperature.CELSIUS,
        "mdi:thermometer",
        SensorDeviceClass.TEMPERATURE,
    ],
    "windstrength": [
        "Wind Strength",
        UnitOfSpeed.KILOMETERS_PER_HOUR,
        "mdi:weather-windy",
        None,
    ],
    "windforce": [
        "Wind Force",
        None,
        "mdi:weather-windy-variant",
        None,
    ],
    "rain": [
        "Rain",
        None,
        "mdi:weather-rainy",
        None],
    "lux": [
        "Illumination",
        LIGHT_LUX,
        None,
        SensorDeviceClass.ILLUMINANCE],
    "valve_volume_flow": [
        "Heating valve volume flow",
        PERCENTAGE,
        None,
        None],
    "humidity": [
        "Humidity",
        PERCENTAGE,
        None,
        SensorDeviceClass.HUMIDITY],
    "co2": [
        "CO2",
        CO2_CONCENTRATION_UNIT,
        None,
        SensorDeviceClass.CO2],
    "voc": [
        "VOC",
        VOC_CONCENTRATION_UNIT,
        None,
        SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS],
}

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_devices, discovery_info=None):
    """ setup """

    _LOGGER.info('FreeAtHome setup sensor')

    fah = hass.data[DOMAIN][config_entry.entry_id]

    devices = fah.get_devices('sensor')
    sensors = []

    for device_object in devices:
        if device_object.type == "temperature":
            sensors.append(FreeAtHomeTemperatureSensor(device_object))
        else:
            sensors.append(FreeAtHomeOtherSensor(device_object))

    # NEW: Also register thermostats as pure temperature sensors
    thermostats = fah.get_devices('thermostat')
    for device_object in thermostats:
        sensors.append(FreeAtHomeThermostatTemperatureSensor(device_object))

    binary_sensors = fah.get_devices('binary_sensor')
    for device_object in binary_sensors:
        if device_object.supports_dimming_status():
            sensors.append(FreeAtHomeDimmingStatusSensor(device_object))

    async_add_devices(sensors)


class FreeAtHomeSensor(SensorEntity):
    """ Interface to the weather sensor devices of Free@Home """
    _name = ''
    sensor_device = None
    _state = None

    def __init__(self, device: FahDevice):
        self.sensor_device = device
        self.type  = self.sensor_device.type
        self._name = self.sensor_device.name
        self._state = self.sensor_device.state
        self._device_class = SENSOR_TYPES[self.type][3]
        self._icon = SENSOR_TYPES[self.type][2]
        self._unit_of_measurement = SENSOR_TYPES[self.type][1]

    @property
    def name(self):
        """Return the display name of this light."""
        return self._name

    @property
    def icon(self):
        """Icon to use in the frontend, if any."""
        return self._icon

    @property
    def device_info(self):
        """Return device id."""
        return self.sensor_device.device_info

    @property
    def unique_id(self):
        """Return the ID """
        return self.sensor_device.unique_id

    @property
    def should_poll(self):
        """Return that polling is not necessary."""
        return False

    @property
    def device_class(self):
        """Return the device class of the sensor."""
        return self._device_class

    async def async_added_to_hass(self):
        """Register callback to update hass after device was changed."""
        async def after_update_callback(device):
            """Call after device was updated."""
            await self.async_update_ha_state(True)
        self.sensor_device.register_device_updated_cb(after_update_callback)

    async def async_update(self):
        """Retrieve latest state."""
        self._state = self.sensor_device.state


class FreeAtHomeOtherSensor(FreeAtHomeSensor):
    def __init__(self, device: FahDevice):
        FreeAtHomeSensor.__init__(self, device)

    @property
    def native_value(self):
        """Return the state of the device."""
        if self._unit_of_measurement == UnitOfSpeed.KILOMETERS_PER_HOUR:
            return ("%.2f" % (float(self._state) * 3.6))
        else:
            return self._state

    @property
    def native_unit_of_measurement(self):
        """Return the unit of measurement of this entity, if any."""
        return self._unit_of_measurement


class FreeAtHomeTemperatureSensor(FreeAtHomeSensor):

    _attr_state_class = SensorStateClass.MEASUREMENT
    
    def __init__(self, device: FahDevice):
        FreeAtHomeSensor.__init__(self, device)

    @property
    def native_value(self):
        """Return the state of the device."""
        return self._state

    @property
    def native_unit_of_measurement(self):
        """Return the unit of measurement of this entity, if any."""
        return self._unit_of_measurement


class FreeAtHomeThermostatTemperatureSensor(SensorEntity):
    """ Current temperature sensor mapped from Free@Home thermostats """
    
    _attr_state_class = SensorStateClass.MEASUREMENT
    
    def __init__(self, device):
        self.sensor_device = device
        self._name = f"{self.sensor_device.name} Temperature"

    @property
    def name(self):
        return self._name

    @property
    def device_info(self):
        return self.sensor_device.device_info

    @property
    def unique_id(self):
        return f"{self.sensor_device.unique_id}/current_temperature"

    @property
    def should_poll(self):
        return False

    @property
    def device_class(self):
        return SensorDeviceClass.TEMPERATURE

    @property
    def native_unit_of_measurement(self):
        return UnitOfTemperature.CELSIUS

    @property
    def native_value(self):
        if self.sensor_device.current_temperature is None:
            return None
        return float(self.sensor_device.current_temperature)

    async def async_added_to_hass(self):
        async def after_update_callback(device):
            await self.async_update_ha_state(True)
        self.sensor_device.register_device_updated_cb(after_update_callback)

    async def async_update(self):
        pass


class FreeAtHomeDimmingStatusSensor(SensorEntity):
    """Expose dimmer rocker actions as a resetting enum sensor."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_has_entity_name = True
    _attr_options = DIMMING_STATUS_OPTIONS
    _attr_translation_key = "dimming_status"

    def __init__(self, device):
        self.binary_device = device
        self._attr_device_info = device.device_info
        self._attr_native_value = DIMMING_STATUS_DEFAULT
        self._attr_translation_placeholders = {
            "channel_id": device.channel_id,
        }
        self._attr_unique_id = f"{device.lookup_key}/dimming_status"

    @property
    def should_poll(self):
        """Return that polling is not necessary."""
        return False

    async def async_added_to_hass(self):
        """Register the decoded datapoint event callback."""
        await super().async_added_to_hass()

        async def datapoint_updated_callback(_, event):
            # Short presses are momentary. Held actions remain visible until
            # the matching dim_stop event returns the sensor to its idle state.
            for status in dimming_status_sequence_from_event(event):
                self._attr_native_value = status
                self.async_write_ha_state()

        self.binary_device.register_datapoint_updated_cb(
            datapoint_updated_callback)
        self.async_on_remove(
            lambda: self.binary_device.unregister_datapoint_updated_cb(
                datapoint_updated_callback))
