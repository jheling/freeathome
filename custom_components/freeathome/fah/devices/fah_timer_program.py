"""Timer programs that run on the SysAP"""
import asyncio
import logging

from .fah_switch import FahSwitch
from ..const import (
        FUNCTION_IDS_TIMER_PROGRAM,
        PID_TIMER_PROGRAM_ON_OFF,
        PID_TIMER_PROGRAM_INFO_ON_OFF,
        PID_SWITCH_ON_OFF,
        PID_ABSOLUTE_SET_VALUE,
        PID_SCENE_CONTROL,
        PID_SET_ABSOLUTE_POSITION_BLINDS,
        PID_SET_ABSOLUTE_POSITION_SLATS,
    )

LOG = logging.getLogger(__name__)

# After a change the timer is read back this often, with this many seconds before each
MODIFY_CHECKS = 3
MODIFY_CHECK_DELAY = 1

# weekDays="012" is Monday to Wednesday
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

# mode of a <timer>. The offset counts minutes, from midnight for a fixed time
# and otherwise from sunrise or sunset.
TIMER_MODE_FIXED = "0"
TIMER_MODE_ASTRO = {
        "1": "sunrise",
        "2": "sunset",
    }


# The web app of the SysAP always sends all of these when it changes a timer
TIMER_SETTINGS = ["mode", "weekDays", "offset", "latest", "earliest",
                  "latestEnabled", "earliestEnabled", "paused"]


def _clock(minutes):
    """Minutes since midnight as HH:MM"""
    return "%02d:%02d" % divmod(int(minutes), 60)


def _timer_action(pairing_id, value):
    """Readable name and value for a datapoint that a timer writes"""
    if pairing_id == PID_SWITCH_ON_OFF:
        return "switch", "on" if value == "1" else "off"
    if pairing_id == PID_ABSOLUTE_SET_VALUE:
        return "brightness", int(float(value))
    # free@home counts from open to closed, Home Assistant the other way round
    if pairing_id == PID_SET_ABSOLUTE_POSITION_BLINDS:
        return "position", 100 - int(float(value))
    if pairing_id == PID_SET_ABSOLUTE_POSITION_SLATS:
        return "tilt_position", 100 - int(float(value))
    if pairing_id == PID_SCENE_CONTROL:
        return "scene", value
    return "pairing_%04x" % pairing_id, value


def _parse_timer(timer, channel_names):
    """Return one <timer> as a dict"""
    mode = timer.get("mode")
    offset = int(timer.get("offset", "0"))

    if mode == TIMER_MODE_FIXED:
        time = _clock(offset)
    else:
        time = TIMER_MODE_ASTRO.get(mode, "mode %s" % mode)
        if offset:
            time += " %+d min" % offset

    target = timer.get("serialNumber", "")
    result = {
            "id": timer.get("uid"),
            "time": time,
            "days": [WEEKDAYS[int(day)] for day in sorted(timer.get("weekDays", ""))],
            "target": channel_names.get(target) or target,
        }

    # The limits only matter for a time that moves with the sun
    if mode != TIMER_MODE_FIXED:
        if timer.get("earliestEnabled") == "1" and timer.get("earliest", "0") != "0":
            result["not_before"] = _clock(timer.get("earliest"))
        if timer.get("latestEnabled") == "1" and timer.get("latest", "1439") != "1439":
            result["not_after"] = _clock(timer.get("latest"))

    if timer.get("paused") == "true":
        result["paused"] = True

    for datapoint in timer.findall("dataPoint"):
        value = datapoint.get("value")
        if value is not None:
            key, value = _timer_action(int(datapoint.get("pairingId"), 16), value)
            result[key] = value

    return result


def _timer_settings(timer):
    """Return one <timer> the way modifyTimeObject expects it"""
    settings = {name: timer.get(name) for name in TIMER_SETTINGS if timer.get(name) is not None}
    settings.setdefault("paused", "false")
    for index, datapoint in enumerate(timer.findall("dataPoint")):
        settings["key%d" % index] = datapoint.get("pairingId")
        settings["value%d" % index] = datapoint.get("value", "")
    return settings


def _channel_names(root):
    """Return the display names of all channels by serial number and channel"""
    names = {}
    for device in root.findall("devices/device"):
        device_name = device.findtext("attribute[@name='displayName']")
        for channel in device.findall("channels/channel"):
            name = channel.findtext("attribute[@name='displayName']") or device_name
            names[device.get("serialNumber") + "/" + channel.get("i")] = name
    return names


def get_timer_programs(root):
    """Return the timers of every program by the serial number of its virtual device

    Every value is a list of readable timers and a dict with their raw settings.
    """
    result = {}
    programs = root.findall("timerPrograms/timerProgram")
    if not programs:
        return result

    channel_names = _channel_names(root)
    for program in programs:
        timers = []
        settings = {}
        for timer in program.findall("timers/timer"):
            try:
                timers.append(_parse_timer(timer, channel_names))
                settings[timer.get("uid")] = _timer_settings(timer)
            except (ValueError, TypeError, IndexError):
                # These are only for display, so never fail the setup on them
                LOG.warning("Cannot read timer %s", timer.get("uid"), exc_info=True)
        result[program.get("virtualDeviceId")] = (timers, settings)
    return result


class FahTimerProgram(FahSwitch):
    """Free@home timer program, which can be enabled and disabled"""
    timers = None
    timer_settings = None

    def pairing_ids(function_id=None):
        if function_id in FUNCTION_IDS_TIMER_PROGRAM:
            return {
                    "inputs": [
                        PID_TIMER_PROGRAM_ON_OFF,
                        ],
                    "outputs": [
                        PID_TIMER_PROGRAM_INFO_ON_OFF,
                        ]
                    }

    async def _set_enabled(self, value):
        # The state follows from the output datapoint, so a program that the
        # SysAP did not switch is not shown as switched.
        await self.client.set_datapoint(
                self.serialnumber, self.channel_id,
                self._datapoints[PID_TIMER_PROGRAM_ON_OFF], value)

    async def turn_on(self):
        """Enable the timer program"""
        await self._set_enabled("1")

    async def turn_off(self):
        """Disable the timer program"""
        await self._set_enabled("0")

    async def modify_timer(self, uid, changes):
        """Change settings of one timer and check that the SysAP took them over

        changes holds raw settings, see TIMER_SETTINGS. Raises ValueError for an
        unknown timer and RuntimeError when the SysAP did not apply the change.
        """
        # The timer may have been edited in the app since the last refresh, and
        # everything that is sent here overwrites it.
        await self.client.refresh_devices()
        if uid not in (self.timer_settings or {}):
            raise ValueError("%s has no timer %s" % (self.name, uid))

        wanted = {**self.timer_settings[uid], **changes}
        if wanted == self.timer_settings[uid]:
            return
        LOG.info("timer program %s (%s) timer %s: %s", self.name, self.lookup_key, uid, wanted)
        await self.client.modify_timer(uid, wanted)

        for _ in range(MODIFY_CHECKS):
            await asyncio.sleep(MODIFY_CHECK_DELAY)
            await self.client.refresh_devices()
            if self.timer_settings.get(uid) == wanted:
                return
        raise RuntimeError("SysAP did not apply the change to timer %s, it now has %s"
                           % (uid, self.timer_settings.get(uid)))

    def update_datapoint(self, dp, value):
        """Receive updated datapoint."""
        if self._datapoints.get(PID_TIMER_PROGRAM_INFO_ON_OFF) == dp:
            self.state = (value == "1")
            LOG.info("timer program %s (%s) dp %s state %s", self.name, self.lookup_key, dp, value)
        else:
            LOG.info("timer program %s (%s) unknown dp %s value %s", self.name, self.lookup_key, dp, value)
