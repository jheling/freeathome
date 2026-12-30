""" Support for Free@Home switches """
import logging

import voluptuous as vol

from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_platform

from .const import DOMAIN
from .fah.devices.fah_timer_program import FahTimerProgram, WEEKDAYS

_LOGGER = logging.getLogger(__name__)

SERVICE_SET_TIMER = "set_timer"
SET_TIMER_SCHEMA = {
        vol.Required("timer"): cv.string,
        vol.Exclusive("time", "moment"): cv.time,
        vol.Exclusive("sun", "moment"): vol.In(["sunrise", "sunset"]),
        vol.Optional("offset"): vol.All(vol.Coerce(int), vol.Range(min=-720, max=720)),
        vol.Optional("days"): vol.All(cv.ensure_list, vol.Length(min=1), [vol.In(WEEKDAYS)]),
        vol.Optional("not_before"): cv.time,
        vol.Optional("not_after"): cv.time,
        vol.Optional("paused"): cv.boolean,
        }


def _minutes(time):
    return str(time.hour * 60 + time.minute)


async def async_setup_entry(hass, config_entry, async_add_devices, discovery_info=None):
    """ switch specific code."""

    _LOGGER.info('FreeAtHome setup switch')

    sysap = hass.data[DOMAIN][config_entry.entry_id]

    entity_platform.async_get_current_platform().async_register_entity_service(
            SERVICE_SET_TIMER, SET_TIMER_SCHEMA, "async_set_timer")

    devices = sysap.get_devices('switch')

    for device_object in devices:
        if isinstance(device_object, FahTimerProgram):
            async_add_devices([FreeAtHomeTimerProgram(device_object)])
        else:
            async_add_devices([FreeAtHomeSwitch(device_object)])


class FreeAtHomeSwitch(SwitchEntity):
    """ Free@home switch """
    switch_device = None
    _name = ''
    _state = None

    def __init__(self, device):
        self.switch_device = device
        self._name = self.switch_device.name
        self._state = self.switch_device.state

    @property
    def name(self):
        """Return the display name of this switch."""
        return self._name

    @property
    def device_info(self):
        """Return device id."""
        return self.switch_device.device_info

    @property
    def unique_id(self):
        """Return the ID """
        return self.switch_device.unique_id

    @property
    def should_poll(self):
        """Return that polling is not necessary."""
        return False

    @property
    def is_on(self):
        """Return true if switch is on."""
        return self._state


    async def async_set_timer(self, **kwargs):
        """Only timer programs have timers."""
        raise ServiceValidationError(f"{self.entity_id} is not a free@home timer program")

    async def async_added_to_hass(self):
        """Register callback to update hass after device was changed."""

        async def after_update_callback(device):
            """Call after device was updated."""
            await self.async_update_ha_state(True)

        self.switch_device.register_device_updated_cb(after_update_callback)

    async def async_turn_on(self, **kwargs):
        """Instruct the switch to turn on."""

        await self.switch_device.turn_on()
        self._state = True

    async def async_turn_off(self, **kwargs):
        """Instruct the switch to turn off."""
        await self.switch_device.turn_off()
        self._state = False

    async def async_update(self):
        """Fetch new state data for this switch.
        This is the only method that should fetch new data for Home Assistant."""
        self._state = self.switch_device.is_on()


class FreeAtHomeTimerProgram(FreeAtHomeSwitch):
    """ Free@home timer program, on while the SysAP runs its timers """
    _attr_has_entity_name = True
    _attr_icon = "mdi:calendar-clock"
    # Changes only when the timers are edited, so not worth a place in the history
    _unrecorded_attributes = frozenset({"timers"})

    @property
    def name(self):
        """Return None, so the entity gets the name of the device."""
        return None

    @property
    def extra_state_attributes(self):
        """Return the timers in this program."""
        return {"timers": self.switch_device.timers}

    async def async_turn_on(self, **kwargs):
        """Enable the program. The state follows from the update of the SysAP."""
        await self.switch_device.turn_on()

    async def async_turn_off(self, **kwargs):
        """Disable the program. The state follows from the update of the SysAP."""
        await self.switch_device.turn_off()

    async def async_set_timer(self, timer, time=None, sun=None, offset=None, days=None,
                              not_before=None, not_after=None, paused=None):
        """Change one timer of this program."""
        if offset is not None and sun is None:
            raise ServiceValidationError("offset only works together with sun")

        changes = {}
        if time is not None:
            changes.update(mode="0", offset=_minutes(time))
        if sun is not None:
            changes.update(mode="1" if sun == "sunrise" else "2", offset=str(offset or 0))
        if days is not None:
            changes["weekDays"] = "".join(sorted({str(WEEKDAYS.index(day)) for day in days}))
        if not_before is not None:
            changes.update(earliest=_minutes(not_before), earliestEnabled="1")
        if not_after is not None:
            changes.update(latest=_minutes(not_after), latestEnabled="1")
        if paused is not None:
            changes["paused"] = "true" if paused else "false"
        if not changes:
            raise ServiceValidationError("Nothing to change")

        try:
            await self.switch_device.modify_timer(timer, changes)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        except Exception as err:
            raise HomeAssistantError(f"Changing the timer failed: {err}") from err
