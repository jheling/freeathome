''' Main Home Assistant interface Free@Home '''
import asyncio
import logging
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, SOURCE_IMPORT
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er, event
from homeassistant.const import CONF_HOST, CONF_USERNAME, CONF_PASSWORD, CONF_PORT, EVENT_HOMEASSISTANT_STOP
import homeassistant.helpers.config_validation as cv

from datetime import datetime

from .migration import migrate_unique_ids
from .monitor import start_monitor
from .const import DOMAIN, CONF_USE_ROOM_NAMES, DEFAULT_USE_ROOM_NAMES, CONF_SWITCH_AS_X, DEFAULT_SWITCH_AS_X, BACKWARD_COMPATIBILE_SWITCH_AS_X

PLATFORMS = [
        "binary_sensor",
        "button",
        "climate",
        "cover",
        "light",
        "lock",
        "scene",
        "sensor",
        "switch"
        ]

SERVICE_DUMP = "dump"
SERVICE_MONITOR = "monitor"
SERVICE_REFRESH = "refresh"

# Validation of the user's configuration
CONFIG_SCHEMA = vol.Schema({
    DOMAIN: vol.Schema({
        vol.Required(CONF_HOST): cv.string,
        vol.Optional(CONF_USERNAME, default='admin'): cv.string,
        vol.Optional(CONF_PASSWORD): cv.string,
        vol.Optional(CONF_USE_ROOM_NAMES,
                     default=DEFAULT_USE_ROOM_NAMES): cv.boolean,
        vol.Optional(CONF_SWITCH_AS_X,
                     default=DEFAULT_SWITCH_AS_X): cv.boolean,
    })
}, extra=vol.ALLOW_EXTRA)

_LOGGER = logging.getLogger(__name__)

async def async_setup(hass: HomeAssistant, base_config: dict):
    """ Setup of the Free@Home interface for Home Assistant ."""
    hass.data.setdefault(DOMAIN, {})
    if DOMAIN not in base_config or hass.config_entries.async_entries(DOMAIN):
        return True

    conf = base_config[DOMAIN]

    hass.async_create_task(
        hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_IMPORT},
            data=conf,
        )
    )

    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    from .fah import pfreeathome

    sysap = pfreeathome.FreeAtHomeSysApp(
            entry.data[CONF_HOST],
            entry.data[CONF_USERNAME],
            entry.data[CONF_PASSWORD])

    sysap.use_room_names = entry.data[CONF_USE_ROOM_NAMES]
    try:
        sysap.switch_as_x = entry.data[CONF_SWITCH_AS_X]
    except KeyError:
        _LOGGER.warning("No switch_as_x option found in saved config, consider adding it")
        sysap.switch_as_x = BACKWARD_COMPATIBILE_SWITCH_AS_X
        
    sysap.component_path = hass.config.path("custom_components")

    # Tells the virtual devices of this SysAP apart from those of another one.
    # Their serial number is the same on every SysAP. The unique id of the
    # entry is the serial number of the SysAP, so it survives a new IP address.
    sysap.sysap_id = entry.unique_id or entry.entry_id

    await sysap.connect()
    if not await sysap.wait_for_connection():
        # Read the reason before disconnecting.
        auth_failed = sysap.authentication_in_error()
        # Stop the client, otherwise it keeps a reconnect loop running
        # in the background for every failed setup attempt.
        await sysap.disconnect()
        if auth_failed:
            raise ConfigEntryAuthFailed(f"Login rejected by free@home SysAP at {entry.data[CONF_HOST]}")
        raise ConfigEntryNotReady(f"Cannot connect to free@home SysAP at {entry.data[CONF_HOST]}")

    # Only from here on the entry exists, so a rejected login is reported
    # through the reauth flow instead of the exception above. A login that is
    # rejected later, for example after the password was changed in free@home,
    # would otherwise stay invisible until the next restart.
    reauth_started = False

    def _handle_rejected_login():
        # The client retries a rejected login every few seconds, so run once.
        # Unloading drops this callback, a new setup registers a fresh one.
        nonlocal reauth_started
        if reauth_started:
            return
        reauth_started = True
        entry.async_start_reauth(hass)
        # Reload so the setup runs again and raises ConfigEntryAuthFailed.
        # That puts the entry visibly into an error state; without it the
        # entry would stay green while every login is being rejected. It
        # also stops the retry loop of the client.
        hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))

    sysap.set_auth_failed_callback(_handle_rejected_login)

    # Every new SysAP notification becomes an event. The fire alarm room
    # arrives this way (topic system.notification, name_id 05C4).
    def _fire_message_event(message):
        hass.bus.async_fire("freeathome_message", {"host": sysap.host, **message})

    sysap.set_message_callback(_fire_message_event)

    hass.data[DOMAIN][entry.entry_id] = sysap

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, sysap.shutdown)

    await sysap.find_devices()

    migrate_unique_ids(er.async_get(hass), sysap, DOMAIN, entry.entry_id)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)           

    async def async_dump_service(call):
        """Handle dump service calls."""
        for sysap in hass.data[DOMAIN].values():
            host = sysap.host
            now_formatted = datetime.now().strftime('%Y_%m_%d_%H_%M_%S')
            filename = f"freeathome_dump_{host}_{now_formatted}.xml"
            with open(hass.config.path(filename), "wt") as f:
                xml = await sysap.get_raw_config(pretty=True)
                f.write(xml)

            _LOGGER.info("Dumped devices for host %s to %s", host, filename)

        return True

    hass.services.async_register(
            DOMAIN,
            SERVICE_DUMP,
            async_dump_service,
            )

    async def async_monitor_service(call):
        """Handle monitor service calls."""
        for sysap in hass.data[DOMAIN].values():
            host = sysap.host
            now_formatted = datetime.now().strftime('%Y_%m_%d_%H_%M_%S')
            filename = f"freeathome_monitor_{host}_{now_formatted}.xml"
            f = open(hass.config.path(filename), "wt")

            _LOGGER.info("Start monitoring for device updates at host %s", host)

            start_monitor(
                sysap, host, f, filename, call.data["duration"],
                lambda delay, action: event.async_call_later(hass, delay, action),
            )

    hass.services.async_register(
            DOMAIN,
            SERVICE_MONITOR,
            async_monitor_service,
            schema=vol.Schema(
                {
                    vol.Optional("duration", default=5): int,
                }
            ),
            )

    async def async_refresh_service(call):
        """Refresh device states from SysAP via getAll without reloading."""
        refreshed_all = bool(hass.data[DOMAIN])
        for sysap in hass.data[DOMAIN].values():
            host = sysap.host
            try:
                ok = await sysap.refresh_devices()
            except Exception as err:
                _LOGGER.warning("Failed to refresh free@home states for host %s: %s", host, err)
                refreshed_all = False
            else:
                if ok:
                    _LOGGER.info("Refreshed free@home device states for host %s", host)
                else:
                    _LOGGER.warning("Refresh returned no config for free@home host %s", host)
                    refreshed_all = False

        return {"refreshed": refreshed_all}

    hass.services.async_register(
            DOMAIN,
            SERVICE_REFRESH,
            async_refresh_service,
            supports_response=SupportsResponse.OPTIONAL,
            )

    return True

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Unload config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    sysap = hass.data[DOMAIN][entry.entry_id]
    # Drop the callback first, so an entry that is being removed cannot open
    # a reauth dialog on the way out.
    sysap.set_auth_failed_callback(None)
    await sysap.disconnect()

    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)

    return unload_ok
