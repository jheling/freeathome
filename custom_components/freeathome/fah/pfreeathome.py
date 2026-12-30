#!/usr/bin/python
# -*- coding: utf-8 -*-
"""
Interface for accessing Free@Home
"""
import aiofiles
import asyncio
import logging
# import urllib.request
import json
import xml.etree.ElementTree as ET
import re
import slixmpp
import zlib
import sys
import os
import random
import ssl
import time
import hmac

from packaging import version
from slixmpp import Message
from slixmpp.xmlstream import ElementBase, ET, register_stanza_plugin
from slixmpp.plugins.xep_0009.binding import py2xml, xml2py
from slixmpp.plugins.xep_0009 import RPCQuery, MethodCall, MethodResponse
from slixmpp.plugins.xep_0060.stanza.pubsub_event import Event, EventItems, EventItem
from slixmpp.exceptions import IqError
from slixmpp import Iq
from slixmpp.util.sasl.mechanisms import SCRAM, sasl_mech

from base64 import b64encode, b64decode
from typing import List, Dict, Optional

bytes_ = bytes

from slixmpp.util import bytes, hash, XOR, quote, num_to_bytes
from slixmpp.util.sasl.client import sasl_mech, Mech, \
                                       SASLCancelled, SASLFailed, \
                                       SASLMutualAuthFailed

from .devices.fah_device import FahDevice
from .devices.fah_switch import FahSwitch
from .devices.fah_trigger import FahTrigger
from .devices.fah_light import FahLight
from .devices.fah_binary_sensor import FahBinarySensor
from .devices.fah_thermostat import FahThermostat
from .devices.fah_light_scene import FahLightScene
from .devices.fah_light_group import FahLightGroup
from .devices.fah_cover import FahCover
from .devices.fah_cover_group import FahCoverGroup
from .devices.fah_sensor import FahSensor
from .devices.fah_lock import FahLock
from .devices.fah_timer_program import FahTimerProgram, get_timer_programs

from .const import (
    NAME_IDS_TO_BINARY_SENSOR_SUFFIX,
    FUNCTION_IDS_AIR_QUALITY_SENSOR,
    FUNCTION_IDS_WEATHER_STATION,
    FUNCTION_IDS_TIMER_PROGRAM,
    PID_SET_ABSOLUTE_POSITION_SLATS,
    PID_SYSAP_INFO_ABSOLUTE_POSITION_SLATS,
    )
from .sysap_messages import new_messages

from .app_indicator import indicate_forever
from .messagereader import MessageReader
from .settings import SettingsFah
from .saslhandler import SaslHandler

LOG = logging.getLogger(__name__)

@sasl_mech(1000)
class SCRAMTweak(SCRAM):
    def process_1(self, challenge: bytes_) -> bytes_:
        self.step = 1

        self.cnonce = bytes(('%s' % random.random())[2:])

        gs2_cbind_flag = b'n'
        authzid = b''
        if self.credentials['authzid']:
            authzid = b'a=' + self.saslname(self.credentials['authzid'])

        self.gs2_header = gs2_cbind_flag + b',' + authzid + b','

        nonce = b'r=' + self.cnonce
        username = b'n=' + self.saslname(self.credentials['username'])

        self.client_first_message_bare = username + b',' + nonce
        self.client_first_message = self.gs2_header + \
                                    self.client_first_message_bare

        return self.client_first_message

class ItemUpdate(ElementBase):
    """ part of the xml message  """
    namespace = 'http://abb.com/protocol/update'
    name = 'update'
    plugin_attrib = name
    interfaces = set('data')


class ItemUpdateEncrypted(ElementBase):
    namespace = 'http://abb.com/protocol/update_encrypted'
    name = 'update'
    plugin_attrib = name
    interfaces = set('data')


def data2py(update):
    """ Convert xml to  a list of args """
    namespace = 'http://abb.com/protocol/update'
    vals = []
    for data in update.xml.findall('{%s}data' % namespace):
        vals.append(data.text)
    return vals


def message2py(mes):
    namespace = 'http://abb.com/protocol/update_encrypted'
    vals = []
    for data in mes.xml.findall('{%s}data' % namespace):
        vals.append(data.text)
    return vals


def get_room_names(xmlroot):
    """ Return the floors and rooms of the installation   """
    floorplan = xmlroot.find('floorplan')
    floornames = {}
    roomnames = {}

    for floor in floorplan.findall('floor'):
        floor_name = floor.get('name')
        floor_uid = floor.get('uid')
        floornames[floor_uid] = floor_name

        roomnames[floor_uid] = {}
        for room in floor.findall('room'):
            room_name = room.get('name')
            room_uid = room.get('uid')
            roomnames[floor_uid][room_uid] = room_name

    return roomnames


def get_names(xmlroot):
    strings = xmlroot.find('strings')
    result = {}

    for string in strings.findall('string'):
        name_id = string.get('nameId')
        name = string.text
        result[name_id] = name

    return result

async def get_json_names(c_path):
    
    async with aiofiles.open(c_path + '/freeathome/names.json', mode='r') as f:
        contents = await f.read()
    data = json.loads(contents)

    result = {}
    
    for i in data['strings']:
        name_id = i['nameId']
        name = i['string']
        result[name_id] = name

    LOG.debug('{} names have been loaded from the backup device name file'.format(len(result)))
    
    return result

def get_attribute(xmlnode, name):
    """ Return an attribute value (xml)   """
    for attributes in xmlnode.findall('attribute'):
        if attributes.get('name') == name:
            return attributes.text
    return ''


def get_input_datapoint(xmlnode, input_name):
    """ Return an input point value (xml)   """
    inputs = xmlnode.find('inputs')
    for datapoints in inputs.findall('dataPoint'):
        if datapoints.get('i') == input_name:
            return datapoints.find('value').text
    return None

def get_output_datapoint(xmlnode, output_name):
    """ Return an output point value (xml)   """
    outputs = xmlnode.find('outputs')
    for datapoints in outputs.findall('dataPoint'):
        if datapoints.get('i') == output_name:
            return datapoints.find('value').text
    return None


def is_output_pairing_id_assigned(xmlnode, pairing_id):
    """Return True if output datapoint has an address assigned"""
    outputs = xmlnode.find('outputs')
    for datapoint in outputs.findall('dataPoint'):
        if int(datapoint.get('pairingId'), 16) == pairing_id:
            if datapoint.find('address') is not None:
                return True
    return False


def get_datapoint_by_pairing_id(xmlnode, type, pairing_id):
    """Returns output datapoint by pairing id."""
    for datapoint in xmlnode.find(type).findall('dataPoint'):
        if int(datapoint.get('pairingId'), 16) == pairing_id:
            return datapoint.get('i')

    return None


def get_addresses(xmlnode, type, pairing_id):
    """Returns the addresses of all datapoints of a type with this pairing id below xmlnode."""
    addresses = set()
    for datapoints in xmlnode.iter(type):
        for datapoint in datapoints.findall('dataPoint'):
            datapoint_pairing_id = datapoint.get('pairingId')
            if datapoint_pairing_id and int(datapoint_pairing_id, 16) == pairing_id:
                addresses.update(address.text for address in datapoint.findall('address'))

    return addresses


def get_parameter_by_parameter_id(xmlnode, type, parameter_id):
    """Returns output parameter by parameter id."""
    for parameter in xmlnode.find(type).findall('parameter'):
        if int(parameter.get('parameterId'), 16) == parameter_id:
            return parameter.get('i')

    return None


def get_datapoints_by_pairing_ids(xmlnode, pairing_ids):
    """Returns a dict with pairing id as key and datapoint number as value."""
    datapoints = {}
    for type, pairing_ids_for_type in pairing_ids.items():
        for pairing_id in pairing_ids_for_type:
            dp = get_datapoint_by_pairing_id(xmlnode, type, pairing_id)
            if dp is not None:
                datapoints[pairing_id] = dp

    return datapoints


def get_parameters_by_parameter_ids(xmlnode, parameter_ids):
    """Returns a dict with parameter id as key and parameter number as value."""
    parameters = {}
    for type, parameter_ids_for_type in parameter_ids.items():
        for parameter_id in parameter_ids_for_type:
            param = get_parameter_by_parameter_id(xmlnode, type, parameter_id)
            if param is not None:
                parameters[parameter_id] = param

    return parameters


def get_all_datapoints_as_str(xmlnode):
    """Returns all datapoints."""
    datapoints = []
    for datapoint in xmlnode.findall('.//dataPoint'):
        dp = datapoint.get('i')
        pid = datapoint.get('pairingId')
        pid_10 = int(pid, 16)
        nameid = datapoint.get('nameId')
        datapoints.append("dp %s pid 0x%s/%s nameid %s" % (dp, pid, pid_10, nameid))

    return datapoints


class Client(slixmpp.ClientXMPP):
    """ Client for connecting to the free@home sysap   """
    found_devices = False
    connect_finished = False
    authenticated = False
    use_room_names = False
    switch_as_x = False
    connect_in_error = False
    auth_in_error = False
    auth_failed_callback = None
    # Plain callable taking one dict, invoked for every new SysAP notification.
    message_callback = None

    
    def _create_lg_ssl_context() -> ssl.SSLContext:
        """Create a SSL context for Free@Home."""
        context = ssl.create_default_context()
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        return context

    _SSL_CONTEXT = _create_lg_ssl_context()    

    def __init__(self, jid, password, host, port, fahversion, iterations=None, salt=None, reconnect=True, component_path=''):
        """x"""
        slixmpp.ClientXMPP.__init__(self, jid, password, sasl_mech="SCRAM-SHA-1", ssl_context=self._SSL_CONTEXT)

        # Per instance, never on the class. With more than one SysAP every
        # client would otherwise fill the same containers, so each config
        # entry sees the devices of all SysAPs and Home Assistant rejects
        # the duplicates with "does not generate unique IDs".
        self.devices = set()
        self.monitored_datapoints = {}
        self.monitored_parameters = {}
        self._update_handlers = []
        # FreeAtHomeSysApp replaces this with a set that survives reconnects.
        self.seen_messages = set()
        self._app_indicator = None

        self.fahversion = fahversion
        self.x_jid = jid
        self._host = host
        self._port = port
        # Not called "reconnect": that name belongs to slixmpp.XMLStream.reconnect(),
        # which the ping keepalive (xep_0199) calls on a ping timeout. A bool in
        # its place made every ping timeout fail with
        # "TypeError: 'bool' object is not callable".
        self.auto_reconnect = reconnect
        self._ping_timeouts = 0
        self._last_ping_timeout = 0.0
        self.component_path = component_path
        # Identifies the SysAP in the unique id of its virtual devices. Set by
        # the caller, since only Home Assistant knows the config entry.
        self.sysap_id = ''

        LOG.info(' version: %s', self.fahversion)

        self.password = password
        self.iterations = iterations
        self.salt = salt

        if version.parse(self.fahversion) >= version.parse("2.3.0"):
            self.saslhandler = SaslHandler(self, self.x_jid, self.password, self.iterations, self.salt)

        import os
        import binascii
        self.requested_jid.resource = binascii.b2a_hex(os.urandom(4)).decode('ascii')

        # handle session_start and message events
        self.add_event_handler("session_start", self.start)
        self.add_event_handler("roster_update", self.roster_callback)
        self.add_event_handler("pubsub_publish", self.pub_sub_callback)
        self.add_event_handler("failed_auth", self.failed_auth)
        self.add_event_handler("disconnected", self._disconnected)

        # register plugins
        self.register_plugin('xep_0030')  # RPC
        self.register_plugin('xep_0060')  # PubSub
        self.register_plugin('xep_0199', {'keepalive': True, 'frequency': 60})  # ping

        self['feature_mechanisms'].unencrypted_scram = True

        register_stanza_plugin(Iq, RPCQuery)
        register_stanza_plugin(RPCQuery, MethodCall)
        register_stanza_plugin(RPCQuery, MethodResponse)

        register_stanza_plugin(Message, Event)
        register_stanza_plugin(Event, EventItems)
        register_stanza_plugin(EventItems, EventItem, iterable=True)
        register_stanza_plugin(EventItem, ItemUpdate)
        register_stanza_plugin(EventItem, ItemUpdateEncrypted)

    # A single unanswered ping does not mean that the connection is gone. One
    # SysAP showed 153 single ping timeouts in three days while updates kept
    # arriving; dropping the connection each time would lose those updates.
    PING_TIMEOUTS_BEFORE_RECONNECT = 3
    # Pings go out every 60 s. A timeout longer ago than this had an answered
    # ping in between, so the count starts again.
    PING_TIMEOUT_WINDOW = 150

    def reconnect(self, wait=2.0, reason="Reconnecting"):
        """Drop the connection and leave the reconnect to _disconnected().

        slixmpp calls this, for example from the ping keepalive. Its own
        implementation would connect again by itself, next to the reconnect
        in _disconnected(), and it would not honour auto_reconnect nor renew
        the SASL handler. Ping timeouts only count until
        PING_TIMEOUTS_BEFORE_RECONNECT of them came in a row.
        """
        if str(reason).startswith("Ping timeout"):
            now = time.monotonic()
            if now - self._last_ping_timeout > self.PING_TIMEOUT_WINDOW:
                self._ping_timeouts = 0
            self._last_ping_timeout = now
            self._ping_timeouts += 1
            if self._ping_timeouts < self.PING_TIMEOUTS_BEFORE_RECONNECT:
                LOG.debug("SysAP did not answer a ping (%d of %d), keeping the connection",
                          self._ping_timeouts, self.PING_TIMEOUTS_BEFORE_RECONNECT)
                return
            LOG.warning("SysAP did not answer %d pings in a row, reconnecting",
                        self._ping_timeouts)
            self._ping_timeouts = 0
        self.disconnect(wait, reason)

    async def _disconnected(self, event):
        """ If connection is lost, try to reconnect """
        LOG.warn("Connection with SysAP lost")
        self.connect_in_error = True
        self._stop_app_indicator()
        if not self.auto_reconnect:
            return

        await asyncio.sleep(2)

        if version.parse(self.fahversion) >= version.parse("2.3.0"):
            self.saslhandler = SaslHandler(self, self.x_jid, self.password, self.iterations, self.salt)

        self.sysap_connect()

    def connecting_in_error(self):
        """For checking if connection is in error or not"""
        return self.connect_in_error

    def authentication_in_error(self):
        """For checking if the connection failed on authentication"""
        return self.auth_in_error

    def sysap_connect(self):
        LOG.info('Connect: %s %s', self._host, self._port )
        super(Client, self).connect(self._host, self._port)


    def connect_ready(self):
        """ Polling if the connection process is ready   """
        return self.connect_finished

    # pylint: disable=unused-argument
    async def start(self, event):
        """ Send precence and Roster (xmpp) """

        if version.parse(self.fahversion) >= version.parse("2.3.0"):
            await self.saslhandler.initiate_key_exchange()

            # The connect has succeeded
        self.authenticated = True

        featurelist = ['http://jabber.org/protocol/caps', 'http://jabber.org/protocol/disco#info']
        if version.parse(self.fahversion) >= version.parse("2.3.0"):
            featurelist.extend(
                ['http://abb.com/protocol/update_encrypted', 'http://abb.com/protocol/update_encrypted+notify',
                 'http://abb.com/protocol/log_encrypted', 'http://abb.com/protocol/log_encrypted+notify'])
            capsversion = 'http://gonicus.de/caps#1.1'
        else:
            featurelist.extend(['http://abb.com/protocol/update', 'http://abb.com/protocol/update+notify',
                                'http://abb.com/protocol/log', 'http://abb.com/protocol/log+notify'])
            capsversion = 'http://gonicus.de/caps#1.0'
        features = {'features': featurelist}

        identity = {'category': 'client', 'itype': 'pc', 'name': 'QxXmpp/JSJaC client'}

        self['xep_0030'].static.add_identity(self.boundjid, capsversion, '', identity)
        self['xep_0030'].static.set_features(self.boundjid, capsversion, '', features)

        LOG.info('send presence')
        self.send_presence()

        self.send_presence_subscription(pto="mrha@busch-jaeger.de/rpc", pfrom=self.boundjid.full)

        if version.parse(self.fahversion) >= version.parse("2.3.0"):
            self.send('<presence xmlns="jabber:client"><c xmlns="http://jabber.org/protocol/caps"'
                      ' ver="1.1" node="http://gonicus.de/caps"/></presence>')
        else:
            self.send('<presence xmlns="jabber:client"><c xmlns="http://jabber.org/protocol/caps"'
                      ' ver="1.0" node="http://gonicus.de/caps"/></presence>')

        LOG.info('get roster')
        self.get_roster()

        self._start_app_indicator()

    def _start_app_indicator(self):
        """ Keep the weather stations reporting live, see app_indicator.py """
        self._stop_app_indicator()
        self._app_indicator = asyncio.ensure_future(indicate_forever(self._send_app_indicator))

    def _stop_app_indicator(self):
        if self._app_indicator is not None:
            self._app_indicator.cancel()
            self._app_indicator = None

    async def _send_app_indicator(self):
        my_iq = await self.send_rpc_iq('RemoteInterface.indicateConnectedApp', timeout=20)
        my_iq.enable('rpc_query')
        fault = my_iq['rpc_query']['method_response']['fault']
        if fault is not None:
            raise RuntimeError(fault['string'])

    def failed_auth(self, event):
        """ If the password in the config is wrong  """
        LOG.error('Free@Home : authentication failed, probably wrong password')
        # Mark the connection as failed before the disconnected event arrives,
        # so wait_for_connection() cannot report success in between.
        self.connect_in_error = True
        self.connect_finished = True
        # Kept apart from connect_in_error, so the caller can tell a rejected
        # login from an unreachable SysAP.
        self.auth_in_error = True

        if self.auth_failed_callback is not None:
            self.auth_failed_callback()

    async def set_datapoint(self, serialnumber, channel_id, datapoint, command):
        """ Send a command to the sysap   """
        LOG.info("set_datapoint %s/%s %s %s", serialnumber, channel_id, datapoint, command)

        name = serialnumber + '/' + channel_id + '/' + datapoint

        try:
            await self.send_rpc_iq('RemoteInterface.setDatapoint',
                                   name, command, callback=self.rpc_callback)
        except IqError as error:
            raise error

    async def set_parameter(self, serialnumber, channel_id, parameter, command):
        """ Send a command to the sysap   """
        LOG.info("set_parameter %s/%s %s %s", serialnumber, channel_id, parameter, command)

        name = serialnumber + '/' + channel_id + '/' + parameter

        try:
            await self.send_rpc_iq('RemoteInterface.setParameter',
                                   name, command, callback=self.rpc_callback)
        except IqError as error:
            raise error

    async def modify_timer(self, uid, settings):
        """Change one timer of a timer program, all settings are strings"""
        my_iq = await self.send_rpc_iq('RemoteInterface.modifyTimeObject',
                                       'timer', uid, settings, timeout=20)
        my_iq.enable('rpc_query')
        fault = my_iq['rpc_query']['method_response']['fault']
        if fault is not None:
            raise RuntimeError(fault['string'])

    def send_rpc_iq(self, command, *argv, timeout=None, callback=None):
        """ Compose a specific message  """

        my_iq = self.make_iq_set()
        my_iq['to'] = 'mrha@busch-jaeger.de/rpc'
        my_iq['from'] = self.boundjid.full
        my_iq.enable('rpc_query')
        my_iq['rpc_query']['method_call']['method_name'] = command
        my_iq['rpc_query']['method_call']['params'] = py2xml(*argv)

        return my_iq.send(timeout=timeout, callback=callback)

    def filter_devices(self, device_class):
        """Returns list of devices, filtered by a specific device class."""
        return [el for el in self.devices if isinstance(el, device_class)]

    def get_devices(self, device_type):
        """ After all the devices have been extracted from the xml file,
        the lists with device objects are returned to HA
        """
        return_type = {}

        if device_type == 'light':
            return self.filter_devices(FahLight) + self.filter_devices(FahLightGroup)
        
        if device_type == 'switch':
            return self.filter_devices(FahSwitch)

        if device_type == 'button':
            return self.filter_devices(FahTrigger)

        if device_type == 'scene':
            return self.filter_devices(FahLightScene)

        if device_type == 'cover':
            return self.filter_devices(FahCover)

        if device_type == 'binary_sensor':
            return self.filter_devices(FahBinarySensor)

        if device_type == 'thermostat':
            return self.filter_devices(FahThermostat)

        if device_type == 'sensor':
            return self.filter_devices(FahSensor)

        if device_type == 'lock':
            return self.filter_devices(FahLock)

        return return_type

    def roster_callback(self, roster_iq):
        """ If the roster callback is called, the initial connection has finished  """
        LOG.debug("Roster callback ")
        self.connect_finished = True

    def rpc_callback(self, my_iq):
        """ Capture messages returning from the sysap  """
        my_iq.enable('rpc_query')

        if my_iq['rpc_query']['method_response']['fault'] is not None:
            fault = my_iq['rpc_query']['method_response']['fault']
            LOG.info(fault['string'])
        else:
            result = xml2py(my_iq['rpc_query']['method_response']['params'])
            LOG.info('method response: %s', result[0])

    async def pub_sub_callback(self, msg):
        """ Process the device update messages of the sysap   """
        # pylint: disable=too-many-nested-blocks
        args = None

        items = msg.xml.find(".//*[@node='http://abb.com/protocol/update_encrypted']")
        if items is not None:
            # This message is encrypted
            if msg["pubsub_event"]["items"]["item"]["update"] is not None:
                args = message2py(msg["pubsub_event"]["items"]["item"]["update"])

                if args:

                    xmessage = self.saslhandler.crypto.decryptPubSub(args[0])

                    update = MessageReader(xmessage)
                    length = update.readUint32BE()

                    got_bytes = update.getRemainingData()
                    try:
                        unzipped = zlib.decompress(got_bytes)
                    except OSError as e:
                        LOG.error(e)
                    except:
                        LOG.error('error zlib.decompress ', sys.exc_info()[0])
                    else:
                        if len(unzipped) != length:
                            LOG.info(
                                "Unexpected uncompressed data length, have=" + str(len(unzipped)) + ", expected=" + str(
                                    length))
                        args[0] = unzipped.decode('utf-8')
        else:
            if msg["pubsub_event"]["items"]["item"]["update"] is not None:
                args = data2py(msg["pubsub_event"]["items"]["item"]["update"])

        # arg contains the devices that changed
        if args:
            await self.update_devices(args[0])

    async def update_devices(self, xml, initializing=False, refresh=False):
        """Parse received update XML and update devices."""
        # Notify update handlers only for push updates, not full-XML state refreshes.
        if not refresh:
            for handler in self._update_handlers:
                handler(xml)

        # Ugly hack: Some SysAPs seem to return invalid XML, i.e. duplicate name attributes
        # Strip them altogether.
        xml_without_names = self.clean_xml(xml)

        root = ET.fromstring(xml_without_names)

        # Notifications (for example the room of a fire alarm) sit next to
        # <devices>, not inside it. At start-up they are only marked as seen.
        self.report_messages(root, initializing)

        updated_devices = set()

        # The full XML also holds the timers of every timer program
        if initializing:
            timer_programs = get_timer_programs(root)
            for device in self.filter_devices(FahTimerProgram):
                device.timers, device.timer_settings = timer_programs.get(device.serialnumber, ([], {}))
                updated_devices.add(device)

        # Iterate over all channels -> devices -> datapoints
        devices = root.find('devices')
        # An update may carry notifications only.
        for device in (devices.findall('device') if devices is not None else []):
            serialnumber = device.get('serialNumber')

            channels = device.find('channels')
            if channels is not None:
                for channel in channels.findall('channel'):
                    channel_id = channel.get('i')

                    # Check if channel has a <function> key. If so, get the current functions sensorMatchCode
                    # and actuatorMatchCode, which serve as a filter for relevant datapoints
                    # This ist mostly useful to correctly set the initial state for binary sensors
                    datapoint_filter_mask = 0xFFFFFFFF

                    xml_function_id = channel.find("attribute[@name='functionId']")
                    if xml_function_id is not None:

                        # Lookup function ID in list of all possible function IDs for this channel
                        function_id = int(xml_function_id.text, 16)
                        xml_function = channel.find("functions/function[@functionId='%04x']" % function_id)

                        if xml_function is not None:
                            # Get sensor and actuator match codes and combine both to act as a datapoint filter
                            sensor_match_code = int(xml_function.get("sensorMatchCode"), 16)
                            actuator_match_code = int(xml_function.get("actuatorMatchCode"), 16)
                            datapoint_filter_mask = sensor_match_code | actuator_match_code

                    datapoints = channel.findall('.//dataPoint') # All available dataPoints
                    parameters = channel.findall('.//parameter') # All available parameters

                    # Update datapoints
                    if datapoints is not None:
                        for datapoint in datapoints:

                            # If match code is present (i.e. initializing), check if match code matches filter
                            match_code_hex = datapoint.get("matchCode")
                            if match_code_hex is not None:
                                match_code = int(match_code_hex, 16)
                                if match_code & datapoint_filter_mask == 0:
                                    continue

                            datapoint_id = datapoint.get('i')

                            # Notify every device that monitors the received datapoint
                            lookup_key = serialnumber + '/' + channel_id + '/' + datapoint_id
                            value = datapoint.find('value')

                            # Do not spam log messages during initialization, or if value is None
                            if not initializing and value is not None:
                                LOG.debug("received datapoint %s = %s", lookup_key, value.text)

                            if lookup_key in self.monitored_datapoints and value is not None:
                                monitoring_device = self.monitored_datapoints[lookup_key]
                                # During a state refresh (getAll), skip stateless buttons/sensors so
                                # no events are replayed and the 840 s cyclic-repeat timer of motion
                                # detectors is left untouched.
                                if refresh and isinstance(monitoring_device, FahBinarySensor):
                                    continue
                                LOG.debug("%s %s: received datapoint %s = %s", monitoring_device.__class__.__name__, monitoring_device.name, lookup_key, value.text)
                                if isinstance(monitoring_device, FahBinarySensor):
                                    monitoring_device.update_datapoint(datapoint_id, value.text, initializing=initializing)
                                else:
                                    monitoring_device.update_datapoint(datapoint_id, value.text)
                                updated_devices.add(monitoring_device)

                    # Update parameters
                    if parameters is not None:
                        for parameter in parameters:

                            # TODO: Do we require matchCode stuff?
                            parameter_id = parameter.get('i')

                             # Notify every device that monitors the received datapoint
                            lookup_key = serialnumber + '/' + channel_id + '/' + parameter_id
                            value = parameter.find('value')

                            # Do not spam log messages during initialization, or if value is None
                            if not initializing and value is not None:
                                LOG.debug("received parameter %s = %s", lookup_key, value.text)

                            if lookup_key in self.monitored_parameters and value is not None:
                                monitoring_device = self.monitored_parameters[lookup_key]
                                LOG.debug("%s %s: received parameter %s = %s", monitoring_device.__class__.__name__, monitoring_device.name, lookup_key, value.text)
                                monitoring_device.update_parameter(parameter_id, value.text)
                                updated_devices.add(monitoring_device)


        for device in updated_devices:
            await device.after_update()

    def clean_xml(self, xml):
        # Ugly hack: Some SysAPs seem to return invalid XML, i.e. duplicate name attributes
        # Strip them altogether.
        duplicates = ["name", "imaginary", "inputPairingId", "outputPairingId"]

        for duplicate in duplicates:
            xml = re.sub(rf"{duplicate}=\"[^\"]*\" ([^>]*){duplicate}=\"[^\"]*\"", r'\1', xml)

        return xml

    def report_messages(self, root, initializing):
        """Pass SysAP notifications not seen before to message_callback."""
        for message in new_messages(root, self.seen_messages):
            if initializing:
                continue
            LOG.info("SysAP %s notification %s %s: %s", self._host, message["topic"], message["name_id"], message["text"])
            if self.message_callback is not None:
                try:
                    self.message_callback(message)
                except Exception:
                    # A broken listener must not stop the device updates.
                    LOG.exception("Handling SysAP notification failed")

    def add_update_handler(self, handler):
        """Add update handler"""
        self._update_handlers.append(handler)

    def clear_update_handlers(self):
        """Clear update handlers"""
        self._update_handlers = []

    def add_devices_for_all_datapoints(self, fah_class: type[FahDevice], channel, channel_id, display_name, device_info, serialnumber, datapoints, parameters, function_id):
        devices = []
        for pairing_id, datapoint in datapoints.items():
            device = self.add_device(fah_class,
                            channel,
                            channel_id,
                            display_name,
                            device_info,
                            serialnumber,
                            datapoints={pairing_id: datapoint},
                            parameters=parameters, function_id=function_id)
            devices.append(device)
        return devices

    def add_device(self, fah_class: type[FahDevice], channel: object, channel_id: str, display_name: str, device_info: object,
                   serialnumber: str,
                   datapoints: dict[str, str],
                   parameters: object, 
                   function_id) -> FahDevice:
        """ Add generic device to the list of light devices   """
        device = fah_class(
                self,
                device_info,
                serialnumber,
                channel_id,
                function_id,
                display_name,
                datapoints=datapoints,
                parameters=parameters)

        self.devices.add(device)

        for datapoint in datapoints.values():
            # State of devices is published only through output datapoints, so do not listen for input datapoints.
            # There may be a better way to check for this.
            if datapoint is None or datapoint[0] == 'i':
                continue
            LOG.debug('Monitoring datapoint ' + serialnumber + '/' + channel_id + '/' + datapoint)
            self.monitored_datapoints[serialnumber + '/' + channel_id + '/' + datapoint] = device

        for parameter in parameters.values():
            if parameter is None or parameter[0] == 'i':
                continue
            LOG.debug('Monitoring parameter ' + serialnumber + '/' + channel_id + '/' + parameter)
            self.monitored_parameters[serialnumber + '/' + channel_id + '/' + parameter] = device

        LOG.info('add device %s  %s %s, datapoints %s, parameters %s', fah_class.__name__, device.lookup_key, display_name, datapoints, parameters)
        return device


    async def get_config(self, pretty=False, timeout=None):
        """Get config file via getAll RPC"""
        pretty_value = 1 if pretty else 0
        my_iq = await self.send_rpc_iq('RemoteInterface.getAll', 'de', 2, pretty_value, 0, timeout=timeout)
        my_iq.enable('rpc_query')

        if my_iq['rpc_query']['method_response']['fault'] is not None:
            fault = my_iq['rpc_query']['method_response']['fault']
            LOG.info(fault['string'])
            return None

        args = xml2py(my_iq['rpc_query']['method_response']['params'])
        return args[0]

    async def refresh_devices(self, timeout=45):
        """Fetch current SysAP XML via getAll and refresh non-event devices."""
        config = await self.get_config(timeout=timeout)
        if config is None:
            return False

        await self.update_devices(config, initializing=True, refresh=True)
        return True

    async def get_all_xml(self):
        config = await self.get_config()

        if config is None:
            return None

        return self.clean_xml(config)


    async def find_devices(self, use_room_names, switch_as_x=False):
        """ Find the devices in the system, this is a big XML file   """
        self.use_room_names = use_room_names
        self.switch_as_x = switch_as_x
        config = await self.get_config()

        if config is not None:
            self.found_devices = True

            # Ugly hack: Some SysAPs seem to return invalid XML, i.e. duplicate name attributes
            # Strip them altogether.
            config_without_names = self.clean_xml(config)

            root = ET.fromstring(config_without_names)

            # make a list of the rooms and other names
            roomnames = get_room_names(root)
            names = get_names(root)
            if names == {}: 
                names = await get_json_names(self.component_path)

            # Now look for the devices
            devices = root.find('devices')

            # A blind group has the slat datapoints whatever its members are.
            # Members with slats listen on the address of the group's slat output.
            slat_addresses = get_addresses(devices, 'inputs', PID_SET_ABSOLUTE_POSITION_SLATS)

            for device in devices.findall('device'):
                device_serialnumber = device.get('serialNumber')
                device_id = device.get('deviceId')
                device_name_id = device.get('nameId')
                device_sw_version = device.get('softwareVersion')

                device_display_name = get_attribute(device, 'displayName')
                device_floor_id = get_attribute(device, 'floor')
                device_room_id = get_attribute(device, 'room')
                device_model = names.get(device_name_id, 'Unknown device ' + device_name_id)

                device_name = device_display_name if device_display_name != '' else device_model
                device_name = device_name + " (" + device_serialnumber + ")"

                LOG.info('Device: device id %s, name id %s, serialnumber %s, display name %s', device_id, device_name_id, device_serialnumber, device_display_name)

                # Ignore devices from Philips Hue, to avoid circular definitions for users with
                # emulated_hue enabled.
                # TODO: Move this to the home assistant component and make it user configurable
                if device.get('isExternal') == 'true' and device.get('interface') == 'hue':
                    LOG.info('Ignoring Hue device with serial number %s', device_serialnumber)
                    continue

                # Ignore devices that are not yet commissioned
                state = device.get('commissioningState')
                if state != 'ready':
                    LOG.info('Ignoring device with serialnumber %s since its commissioning state is not ready', device_serialnumber)
                    continue

                channels_xml = device.find('channels')

                # Ignore devices without channels
                if channels_xml is None:
                    LOG.info('Ignoring device with serialnumber %s since has no channels', device_serialnumber)
                    continue

                # There may be a device-level parameter called deviceChannelSelector. Each possible value of that
                # parameter has a mask attribute. This mask can be used to filter applicable channelSelectors,
                # see below.
                device_filter_mask = 0xFFFFFFFF
                device_channel_selector_parameter = device.find("./parameters/parameter[@deviceChannelSelector='true']")
                if device_channel_selector_parameter is not None:
                    parameter_value = device_channel_selector_parameter.find("value").text
                    device_filter_mask = int(parameter_value, 16) # e.g. '00000001' -> 0x00000001

                # Filter channels based on channelSelector
                # There is a device-level parameter called channelSelector. Each possible value of that parameter
                # has a mask attribute. This mask can be used to filter channels that should be active.
                # E.g. consider a sensor unit 1-gang. The sensor unit has two modes:
                # 1. Rocker (aka on/off): mask 00000001
                # 2. Push button: mask 00000002
                # The sensor unit has three channels:
                # 1. ch0000 (On/off): mask 00000001
                # 2. ch0001 (Push button top): mask 00000002
                # 3. ch0002 (Push button bottom: mask 00000002
                # --> In Rocker mode, ch0000 is active, in Push button mode ch0001 and ch0002 is active
                filter_mask = 0xFFFFFFFF
                channel_selector_parameters = device.findall("./parameters/parameter[@channelSelector='true']")
                for channel_selector_parameter in channel_selector_parameters:
                    # Check if matchCode matches deviceChannelSelector (see above)
                    parameter_mask = int(channel_selector_parameter.get("matchCode"), 16)
                    if parameter_mask & device_filter_mask:
                        # See which option user has selected, e.g. '1'
                        parameter_value = channel_selector_parameter.find("value").text
                        # Find that option in the list of options
                        option = channel_selector_parameter.find("./valueEnum/option[@key='{}']".format(parameter_value))
                        # Get filter mask from mask attribute
                        if option is not None:
                            filter_mask = int(option.get('mask'), 16) # e.g. '00000001' -> 0x00000001

                device_info = {
                        "configuration_url": "http://{}/".format(self._host),
                        "identifiers": {("freeathome", device_serialnumber)},
                        "name": device_name,
                        "model": device_model,
                        "sw_version": device_sw_version,
                        }

                for channel in channels_xml.findall('channel'):
                    channel_id = channel.get('i')
                    channel_name_id = int(channel.get('nameId'), 16)
                    channel_name_id_hex = channel.get('nameId')
                    function_id = get_attribute(channel, 'functionId')
                    function_id = int(function_id, 16) if (function_id is not None and function_id != '') else None

                    # Check if channel matches filter mask
                    channel_mask = int(channel.get("mask"), 16)
                    if not channel_mask & filter_mask:
                        LOG.info('Ignoring serialnumber %s, channel_id %s, function ID %s since its channel mask %08x does not match device filter mask %08x', device_serialnumber, channel_id, function_id, channel_mask, filter_mask)
                        continue

                    same_location = channel.get('sameLocation')
                    channel_display_name = get_attribute(channel, 'displayName')
                    channel_floor_id = get_attribute(channel, 'floor')
                    channel_room_id = get_attribute(channel, 'room')

                    # TODO: Move this to the custom component part
                    # Use room information from device if channel is in same location
                    floor_id = device_floor_id if channel_floor_id == '' or same_location == 'true' else channel_floor_id
                    room_id = device_room_id if channel_room_id == '' or same_location == 'true' else channel_room_id
                    LOG.debug('Device floor/room ID %s/%s, channel floor/room ID %s/%s', device_floor_id, device_room_id, channel_floor_id, channel_room_id)

                    # Use device display name if not configured on channel
                    display_name = channel_display_name if channel_display_name != '' else device_display_name

                    # Use serial number and channel if no name is configured
                    if display_name == '':
                        display_name = device_serialnumber + '/' + channel_id

                    # Add room name to display name if user wishes so
                    room_suffix = ''
                    if floor_id != '' and room_id != '' and self.use_room_names:
                        room_suffix = ' (' + roomnames[floor_id][room_id] + ')'

                    # Timer programs are never assigned to a room
                    if function_id in FUNCTION_IDS_TIMER_PROGRAM:
                        display_name = 'Timer ' + display_name
                        # The entity takes over the name of the device
                        device_info = {**device_info, "name": display_name}
                    elif room_id == '':
                        LOG.info('Ignoring serialnumber %s, channel_id %s, function ID %s since it is not assigned to a room', device_serialnumber, channel_id, function_id)
                        continue

                    LOG.info('Encountered serialnumber %s, channel_id %s, function ID %s', device_serialnumber, channel_id, function_id)
                    LOG.debug(get_all_datapoints_as_str(channel))

                    entity_created = False

                    # Ask all classes if the current function ID should be handled
                    for fah_class in [FahLight, FahSwitch, FahTrigger, FahCover, FahCoverGroup, FahBinarySensor, FahThermostat, FahLightScene, FahLightGroup, FahSensor, FahLock, FahTimerProgram]:
                        # Add position suffix to name, e.g. 'LT' for left, top
                        position_suffix = NAME_IDS_TO_BINARY_SENSOR_SUFFIX.get(channel_name_id, '')

                        # If function should be handled, it returns a list of relevant pairing IDs
                        if fah_class in [FahLight, FahSwitch]:
                            # Handle special case for lights and switches,
                            # based on switch_as_x feature, different pairing IDs are returned
                            pairing_ids = fah_class.pairing_ids(function_id, switch_as_x=self.switch_as_x)
                        else:
                            pairing_ids = fah_class.pairing_ids(function_id)

                        # List of pairing IDs was returned, so given class wants to handle the current
                        # function with the returned pairing IDs.
                        if pairing_ids is not None:
                            datapoints = get_datapoints_by_pairing_ids(channel, pairing_ids)

                            # Only offer tilt for a blind group if a member has slats
                            if fah_class is FahCoverGroup and \
                                    not get_addresses(channel, 'outputs', PID_SET_ABSOLUTE_POSITION_SLATS) & slat_addresses:
                                datapoints.pop(PID_SET_ABSOLUTE_POSITION_SLATS, None)
                                datapoints.pop(PID_SYSAP_INFO_ABSOLUTE_POSITION_SLATS, None)

                            # Create an empty for all non thermostat devices
                            parameters = {}

                            # TODO: Get parameters for all device types
                            if(fah_class in  [FahThermostat]):
                                parameter_ids = fah_class.parameter_ids(function_id)
                                parameters = get_parameters_by_parameter_ids(channel,parameter_ids)

                            # There is at least one matching datapoint for requested pairing IDs, so
                            # add the device
                            if not all(value is None for value in datapoints.values()):
                                entity_created = True
                                if function_id in FUNCTION_IDS_AIR_QUALITY_SENSOR:
                                    self.add_devices_for_all_datapoints(fah_class, channel, channel_id, display_name + position_suffix + room_suffix, device_info, device_serialnumber, datapoints=datapoints, parameters = parameters, function_id=function_id)
                                elif function_id in FUNCTION_IDS_WEATHER_STATION:    
                                    # extract extra names for weather station
                                    if channel_name_id_hex in names:
                                        channel_name = names[channel_name_id_hex]
                                    else:
                                        channel_name = display_name + position_suffix
                                    # One device per datapoint, because the wind channel carries both
                                    # wind speed and wind force.
                                    self.add_devices_for_all_datapoints(fah_class, channel, channel_id, channel_name + room_suffix, device_info, device_serialnumber, datapoints=datapoints, parameters = parameters, function_id=function_id)
                                        
                                else:
                                    self.add_device(fah_class, channel, channel_id, display_name + position_suffix + room_suffix, device_info, device_serialnumber, datapoints=datapoints, parameters = parameters, function_id=function_id)

                    if not entity_created:
                        LOG.debug('No entity for serialnumber %s, channel_id %s, function ID %s', device_serialnumber, channel_id, function_id)

            # Update all devices with initial state
            await self.update_devices(config, initializing=True)

class FreeAtHomeSysApp(object):
    """"  This class connects to the Busch Jeager Free @ Home sysapp
          parameters in configuration.yaml
          host       - Ip adress of the sysapp device
          username
          password
          use_room_names - Show room names with the devices
          switch_as_x - Enable switch_as_x feature
    """

    def __init__(self, host, user, password):
        """ x   """
        self._host = host
        self._port = 5222
        self._user = user
        self._jid = None
        self._password = password
        self.xmpp = None
        self._use_room_names = False
        self._switch_as_x = False
        self.reconnect = True
        self._component_path = ''
        self._sysap_id = ''
        # Optional plain callable, invoked when the SysAP rejects the login.
        # Keeps this module free of any Home Assistant import.
        self.auth_failed_callback = None
        self.message_callback = None
        # Lives here and not in the client, so a reconnect does not repeat
        # notifications that were already reported.
        self._seen_messages = set()

    @property
    def host(self):
        """Getter for host"""
        return self._host

    @property
    def use_room_names(self):
        """ getter use_room_names   """
        return self._use_room_names

    @use_room_names.setter
    def use_room_names(self, value):
        """ setter user_room_names   """
        self._use_room_names = value

    @property
    def switch_as_x(self):
        """ getter switch_as_x   """
        return self._switch_as_x
    
    @switch_as_x.setter
    def switch_as_x(self, value):
        """ setter switch_as_x   """
        self._switch_as_x = value

    @property
    def component_path(self):
        """ getter component_path   """
        return self._component_path

    @component_path.setter
    def component_path(self, value):
        """ setter component_path   """
        self._component_path = value

    @property
    def sysap_id(self):
        """ getter sysap_id   """
        return self._sysap_id

    @sysap_id.setter
    def sysap_id(self, value):
        """ setter sysap_id   """
        self._sysap_id = value

    async def connect(self):
        """ connect to the Free@Home sysap   """
        settings = SettingsFah(self._host)
        await settings.load_json()
        self._jid = settings.get_jid(self._user)

        iterations = None
        salt = None
        self.xmpp = None

        LOG.info('Connect Free@Home  %s ', self._jid)

        if self._jid is not None:
            fahversion = settings.get_flag('version')

            if version.parse(fahversion) >= version.parse("2.3.0"):
                iterations, salt = settings.get_scram_settings(self._user, 'SCRAM-SHA-256')
            # create xmpp client
            self.xmpp = Client(self._jid, self._password, self._host, self._port, fahversion, iterations, salt, self.reconnect, self._component_path)
            self.xmpp.auth_failed_callback = self.auth_failed_callback
            self.xmpp.sysap_id = self._sysap_id
            self.xmpp.message_callback = self.message_callback
            self.xmpp.seen_messages = self._seen_messages
            # connect
            self.xmpp.sysap_connect()

    async def disconnect(self):
        """Disconnect from sysap."""
        if self.xmpp is not None:
            # Make sure that client does not reconnect
            LOG.info("Disconnecting connection with Free@Home")
            self.xmpp.auto_reconnect = False
            self.xmpp.disconnect()

        return True

    async def shutdown(self, event=None):
        LOG.info("Detecting shutdown home assistant")
        await self.disconnect()

    def set_auth_failed_callback(self, callback):
        """ Register a callable that is invoked when the sysap rejects the login """
        self.auth_failed_callback = callback
        # Also reaches a client that is already connected, so the caller can
        # register the callback after a successful setup.
        if self.xmpp is not None:
            self.xmpp.auth_failed_callback = callback

    def set_message_callback(self, callback):
        """ Register a callable that receives every new sysap notification """
        self.message_callback = callback
        if self.xmpp is not None:
            self.xmpp.message_callback = callback

    def authentication_in_error(self):
        """ True if the last attempt failed on authentication, not on the connection """
        return self.xmpp is not None and self.xmpp.authentication_in_error()

    async def wait_for_connection(self):
        """ Wait til connection is made, if failed at first attempt retry until success """
        if self.xmpp is not None:
            while self.xmpp.connect_ready() is False and self.xmpp.connecting_in_error() is False:
                LOG.info('waiting for connection')
                await asyncio.sleep(1)
            if self.xmpp.connect_in_error is True:
                return False
            else:
                return True

    def get_devices(self, device_type):
        """ Get devices of a specific type from the sysap   """
        return self.xmpp.get_devices(device_type)

    async def get_all_xml(self):
        """ get the whole xml """
        try:
            xml = await self.xmpp.get_all_xml()
            return xml
        except IqError as error:
            raise error

    def get_raw_config(self, pretty=False):
        """Return raw config"""
        return self.xmpp.get_config(pretty=pretty)

    def add_update_handler(self, handler):
        """Add update handler"""
        self.xmpp.add_update_handler(handler)

    def clear_update_handlers(self):
        """Clear update handlers"""
        self.xmpp.clear_update_handlers()

    async def find_devices(self):
        """ find all the devices on the sysap   """
        try:
            await self.xmpp.find_devices(self._use_room_names, self._switch_as_x)
        except IqError as error:
            raise error

    async def refresh_devices(self, timeout=45):
        """Refresh device states from SysAP without reconnecting."""
        if self.xmpp is None:
            return False
        return await self.xmpp.refresh_devices(timeout=timeout)
