"""Async Odelic BLE Mesh client for Home Assistant."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import Callable, Sequence
from typing import Any

from .crypto import OdelicCrypto
from .exceptions import AuthenticationError, MeshConnectionError, ProtocolError
from .light import OdelicGroup, OdelicLight
from .protocol import (
    BROADCAST_ADDRESS,
    CENTRAL_GET_PWD_CMD,
    CHANNEL,
    CMD_ID,
    EXIT_CMD,
    MSG_ID,
    PACKET_TYPE,
    SET_LINK_CMD,
    build_all_power,
    build_get_group_id,
    build_get_product_id,
    build_get_status,
    build_group_assign,
    build_group_cct,
    build_group_nightlight,
    build_group_power,
    build_group_remove,
    build_group_rgb,
    build_group_rgb_loop,
    build_light_cct,
    build_light_nightlight,
    build_light_power,
    build_light_rgb,
    build_light_rgb_loop,
    build_password_response,
    build_phone_advertisement,
    build_ping_all,
    build_scene_recall,
    build_scene_save,
    parse_data_event,
    parse_group_id_response,
    parse_mesh_info_cmd,
    parse_ping_response,
    parse_product_id_response,
    parse_status_response,
    parse_virtual_addr_cmd,
)
from .transport import MeshTransport

logger = logging.getLogger(__name__)

# Device encryption modes
DEVICE_TYPE_STANDARD = 0  # Standard plaintext BLE mesh lights
DEVICE_TYPE_ENCRYPTED = 1  # Encrypted (0x06 + 4B nonce XOR + AES-128-ECB)

EventListener = Callable[[str, Any], None]


class OdelicMesh:
    """High-level asynchronous controller for an Odelic BLE mesh network."""

    def __init__(
        self,
        home_id: int,
        password: str,
        transport: MeshTransport,
        *,
        client_id: bytes | None = None,
        stop_adv_after_welcome: bool = True,
        device_names: dict[str, str] | None = None,
        group_names: dict[int, str] | None = None,
    ) -> None:
        self.crypto = OdelicCrypto(home_id, password)
        self.transport = transport
        self.client_id = client_id if client_id is not None else secrets.token_bytes(6)
        if len(self.client_id) != 6:
            raise ValueError("client_id must be 6 bytes")
        self.stop_adv_after_welcome = stop_adv_after_welcome
        self._device_names: dict[str, str] = {k.upper(): v for k, v in (device_names or {}).items()}
        self._group_names: dict[int, str] = dict(group_names or {})

        # Connection / session state
        self.connected: bool = False
        self.bridge_mac: str | None = None
        self.device_type: int = DEVICE_TYPE_STANDARD
        self.own_vaddr: bytes = bytes(4)
        self.mesh_root_mac: str | None = None
        self.reported_device_count: int = 0
        self._backup_peers: set[str] = set()
        self._peer_types: dict[str, int] = {}

        # Segment reassembly buffer
        self._seg_buf = bytearray()
        self._seg_seq = 0

        # Discovered lights & groups
        self.lights_by_mac: dict[str, OdelicLight] = {}
        self.lights_by_vaddr: dict[bytes, OdelicLight] = {}
        self.last_rx_time: float = 0.0
        self._status_replied_macs: set[str] = set()

        # Async synchronization events
        self._welcome_event = asyncio.Event()
        self._vaddr_event = asyncio.Event()
        self._accepting_welcome: bool = False
        self._auth_error: Exception | None = None
        self._group_verify_waiters: dict[bytes, tuple[int, asyncio.Event]] = {}
        self._listeners: list[EventListener] = []

        self.transport.set_rx_handler(self._on_rx)
        self.transport.set_connection_handler(self._on_connection)

    @property
    def home_id(self) -> int:
        assert self.crypto.home_id is not None
        return self.crypto.home_id

    @property
    def password(self) -> str:
        assert self.crypto.password is not None
        return self.crypto.password

    @property
    def lights(self) -> list[OdelicLight]:
        return sorted(self.lights_by_mac.values(), key=lambda light: light.mac)

    @property
    def groups(self) -> dict[int, OdelicGroup]:
        grouped: dict[int, OdelicGroup] = {}
        for light in self.lights:
            gid = light.group_id
            if gid == 255:
                continue
            if gid not in grouped:
                grouped[gid] = OdelicGroup(
                    group_id=gid,
                    mesh=self,
                    name=self._group_names.get(gid),
                )
            grouped[gid].lights.append(light)
        # Propagate known light state onto group summaries (prefer ON lights for brightness/CCT)
        for grp in grouped.values():
            states = [lt.is_on for lt in grp.lights if lt.is_on is not None]
            if states:
                grp.is_on = any(states)
            source_lights = [lt for lt in grp.lights if lt.is_on] or grp.lights
            brights = [lt.brightness for lt in source_lights if lt.brightness is not None]
            if brights:
                grp.brightness = brights[0]
            temps = [lt.color_temp for lt in source_lights if lt.color_temp is not None]
            if temps:
                grp.color_temp = temps[0]
        return dict(sorted(grouped.items()))

    def add_listener(self, listener: EventListener) -> None:
        """Register an observer ``callback(event_name, payload)`` for live state updates."""
        if listener not in self._listeners:
            self._listeners.append(listener)

    def remove_listener(self, listener: EventListener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _notify_listeners(self, event: str, payload: Any = None) -> None:
        for listener in list(self._listeners):
            try:
                listener(event, payload)
            except Exception:
                logger.debug("Listener error for %s", event, exc_info=True)

    # ------------------------------------------------------------------
    # Context manager & Connection lifecycle
    # ------------------------------------------------------------------

    async def __aenter__(self) -> OdelicMesh:
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.disconnect()

    async def connect(self, timeout: float = 20.0) -> None:
        """Join the Odelic BLE mesh and wait for the handshake to finish."""
        # Reset prior per-connection transport state (keeping BlueZ's GATT app registered)
        await self.transport.reset_session()

        self._welcome_event.clear()
        self._vaddr_event.clear()
        self._auth_error = None
        self.connected = False
        self.bridge_mac = None
        self.device_type = DEVICE_TYPE_STANDARD
        self.own_vaddr = bytes(4)
        self.reported_device_count = 0
        self._seg_buf.clear()
        self._seg_seq = 0
        self._backup_peers.clear()
        self._peer_types.clear()
        self.crypto.reset_sessions()

        self._accepting_welcome = True
        try:
            if self.transport.is_peripheral:
                adv = build_phone_advertisement(self.home_id, self.client_id)
                logger.info(
                    "Starting peripheral join (HomeID=%d, client_id=%s)",
                    self.home_id,
                    self.client_id.hex(),
                )
                await self.transport.start(adv_manufacturer_data=adv)
            else:
                logger.info("Starting central join (HomeID=%d)", self.home_id)
                await self.transport.start()
                # Request password challenge once GATT client is ready
                await self.transport.send(CENTRAL_GET_PWD_CMD)

            try:
                await asyncio.wait_for(self._welcome_event.wait(), timeout=timeout)
            except TimeoutError as exc:
                raise MeshConnectionError(
                    f"Timed out waiting {timeout:.1f}s for an Odelic light to join the mesh "
                    f"(HomeID={self.home_id}). Ensure lights are powered on and within BLE range."
                ) from exc

            if self._auth_error is not None:
                raise self._auth_error

            # Wait briefly for GET_VIRTUAL_ADDR (01 0a <own_vAddr>) which follows WELCOME
            if self.own_vaddr == bytes(4):
                try:
                    await asyncio.wait_for(self._vaddr_event.wait(), timeout=3.0)
                except TimeoutError:
                    logger.warning("Did not receive GET_VIRTUAL_ADDR after WELCOME; using 00000000")

            if self.transport.is_peripheral and self.stop_adv_after_welcome:
                await self.transport.stop_advertising()
        except MeshConnectionError:
            self.connected = False
            self.bridge_mac = None
            await self.transport.reset_session()
            raise
        except BaseException:
            self.connected = False
            self.bridge_mac = None
            await self.transport.stop()
            raise
        finally:
            self._accepting_welcome = False

        self._notify_listeners(
            "connected", {"bridge_mac": self.bridge_mac, "vaddr": self.own_vaddr}
        )

    async def disconnect(self, *, close_transport: bool = True) -> None:
        """Cleanly exit the mesh and stop (or reset) the BLE transport.

        Pass ``close_transport=False`` when disconnecting transiently prior to
        reconnecting so peripheral transports like BlueZ keep their GATT
        application registered instead of leaking GATT handles.
        """
        was_connected = self.connected
        if was_connected:
            try:
                if self.transport.is_peripheral:
                    if self.transport.supports_targeted_notify:
                        for peer in list(self._backup_peers):
                            await self.transport.send(EXIT_CMD, peer_mac=peer)
                    await self.transport.send(EXIT_CMD, peer_mac=self.bridge_mac)
            except Exception:
                logger.debug("Ignoring EXIT_CMD send error during disconnect", exc_info=True)
        if close_transport:
            await self.transport.stop()
        else:
            await self.transport.reset_session()
        self.connected = False
        self.bridge_mac = None
        self.own_vaddr = bytes(4)
        self._backup_peers.clear()
        self._peer_types.clear()
        self.crypto.reset_sessions()
        if was_connected:
            self._notify_listeners("disconnected", None)

    # ------------------------------------------------------------------
    # Low-level TX / RX & Protocol State Machine
    # ------------------------------------------------------------------

    def _should_encrypt_tx(self) -> bool:
        """Return True if outgoing DATA_EVENT packets must be encrypted."""
        if not self.transport.is_peripheral:
            return True
        return self.device_type == DEVICE_TYPE_ENCRYPTED

    async def send_data_event(self, data_event: bytes) -> None:
        """Send a ``DATA_EVENT`` packet (encrypting automatically for encrypted/Central peers)."""
        if not self.connected:
            raise MeshConnectionError("Not connected to Odelic mesh")
        wire = data_event
        if self._should_encrypt_tx():
            if not self.bridge_mac:
                raise MeshConnectionError("No bridge MAC for encrypted send")
            if self.crypto.get_device_nonce(self.bridge_mac) is None:
                self.connected = False
                self._notify_listeners("disconnected", self.bridge_mac)
                raise MeshConnectionError(
                    f"Missing session nonce for encrypted bridge {self.bridge_mac}; reconnecting"
                )
            wire = self.crypto.encrypt_mesh_packet(self.bridge_mac, data_event)
        logger.debug("TX -> %s: %s", self.bridge_mac, wire.hex())
        await self.transport.send(wire, peer_mac=self.bridge_mac)
        self._notify_listeners("tx", wire)

    async def _on_connection(self, peer_mac: str, connected: bool) -> None:
        mac = peer_mac.upper()
        if not connected:
            self.crypto.remove_device(mac)
            self._peer_types.pop(mac, None)
            self._backup_peers.discard(mac)
            if self.bridge_mac == mac:
                self.connected = False
                self.bridge_mac = None
                self._notify_listeners("disconnected", mac)

    async def _on_rx(self, peer_mac: str, raw: bytes) -> None:
        mac = peer_mac.upper()
        if not raw:
            return
        self.last_rx_time = time.monotonic()
        logger.debug("RX <- %s: %s", mac, raw.hex())
        self._notify_listeners("rx", {"mac": mac, "data": raw})

        # 1. Detect encrypted peripheral login challenge
        if len(raw) >= 2 and raw[0] == PACKET_TYPE.CMD and raw[1] == CMD_ID.PERIPHERAL_LOGIN:
            self._peer_types[mac] = DEVICE_TYPE_ENCRYPTED

        # 2. Segment reassembly (04 04 <seq> <data...>)
        data = raw
        if len(data) >= 3 and data[0] == PACKET_TYPE.MESH_EVENT and data[1] == 0x04:
            assembled = self._reassemble_segment(data)
            if assembled is None:
                return
            data = assembled

        # 3. Decrypt type 0x06 encrypted packets before dispatching
        pdu_type = data[0]
        if pdu_type == PACKET_TYPE.ENCRYPTED_DATA_EVENT:
            try:
                data = self.crypto.decrypt_mesh_packet(mac, data)
            except Exception as exc:
                logger.warning("Failed to decrypt 0x06 packet from %s: %s", mac, exc)
                return
            pdu_type = data[0]

        if pdu_type == PACKET_TYPE.CMD and len(data) >= 2:
            await self._handle_cmd(mac, data)
        elif pdu_type == PACKET_TYPE.RESPONSE and len(data) >= 2:
            await self._handle_response(mac, data)
        elif pdu_type == PACKET_TYPE.DATA_EVENT and len(data) >= 6:
            self._handle_data_event(data)
        elif pdu_type == PACKET_TYPE.MESH_EVENT:
            logger.debug("MESH_EVENT from %s: %s", mac, data.hex())

    def _reassemble_segment(self, frame: bytes) -> bytes | None:
        seq_byte = frame[2]
        seq = seq_byte & 0x0F
        total = (seq_byte >> 4) & 0x0F
        if seq == self._seg_seq + 1:
            self._seg_buf.extend(frame[3:])
            self._seg_seq = seq
            if seq == total:
                result = bytes(self._seg_buf)
                self._seg_buf.clear()
                self._seg_seq = 0
                return result
        else:
            self._seg_buf.clear()
            self._seg_seq = 0
        return None

    async def _handle_cmd(self, mac: str, data: bytes) -> None:
        cmd = data[1]
        is_backup = self.bridge_mac is not None and self.bridge_mac != mac

        if cmd == CMD_ID.GET_PASSWORD and len(data) == 6:
            # Standard plaintext password request: 01 00 <home_id:4>
            if not self._accepting_welcome and not self.connected:
                logger.debug("Ignoring unsolicited GET_PASSWORD from %s outside connect()", mac)
                return
            if self._peer_types.get(mac, DEVICE_TYPE_STANDARD) == DEVICE_TYPE_STANDARD:
                req_home_id = int.from_bytes(data[2:6], "little")
                if req_home_id != self.home_id:
                    logger.warning("Ignoring GET_PASSWORD for different HomeID %d", req_home_id)
                    return
                if is_backup and not self.transport.supports_targeted_notify:
                    # Do not broadcast handshake replies on shared-notify transports (BlueZ)
                    logger.debug("Ignoring backup peer GET_PASSWORD from %s (shared notify)", mac)
                    return
                if (
                    not is_backup
                    and self.transport.is_peripheral
                    and self.stop_adv_after_welcome
                    and not self.transport.supports_targeted_notify
                ):
                    await self.transport.stop_advertising()
                resp = build_password_response(self.home_id, self.password)
                await self.transport.send(resp, peer_mac=mac)
                if is_backup:
                    self._backup_peers.add(mac)
            return

        if cmd == CMD_ID.PERIPHERAL_LOGIN:
            if len(data) != 18:
                logger.warning(
                    "Unexpected PERIPHERAL_LOGIN length (%dB) from %s: %s",
                    len(data),
                    mac,
                    data.hex(),
                )
                return
            # Encrypted peripheral login challenge: 01 19 <enc16>
            if not self._accepting_welcome and not self.connected:
                logger.debug("Ignoring unsolicited PERIPHERAL_LOGIN from %s outside connect()", mac)
                return
            if is_backup and not self.transport.supports_targeted_notify:
                logger.debug("Ignoring backup peer PERIPHERAL_LOGIN from %s (shared notify)", mac)
                return
            try:
                reply = self.crypto.handle_peripheral_login_challenge(mac, data[2:18])
            except AuthenticationError as exc:
                self._auth_error = exc
                self._welcome_event.set()
                return
            if (
                not is_backup
                and self.transport.is_peripheral
                and self.stop_adv_after_welcome
                and not self.transport.supports_targeted_notify
            ):
                await self.transport.stop_advertising()
            await self.transport.send(reply, peer_mac=mac)
            if is_backup:
                self._backup_peers.add(mac)
            return

        if cmd == CMD_ID.WELCOME:
            if not self._accepting_welcome and not self.connected:
                logger.debug(
                    "Ignoring unsolicited WELCOME from %s outside connect(); sending EXIT_CMD", mac
                )
                try:
                    await self.transport.send(EXIT_CMD, peer_mac=mac)
                except Exception:
                    pass
                return
            if is_backup:
                self._backup_peers.add(mac)
                if self.transport.supports_targeted_notify:
                    # Notify secondary/backup bridge lights with SET_LINK (01 10)
                    await self.transport.send(SET_LINK_CMD, peer_mac=mac)
                else:
                    logger.debug(
                        "Skipping SET_LINK for backup peer %s on shared-notify transport", mac
                    )
                return
            dev_type = self._peer_types.get(mac, DEVICE_TYPE_STANDARD)
            if dev_type == DEVICE_TYPE_ENCRYPTED and self.crypto.get_device_nonce(mac) is None:
                logger.warning(
                    "Ignoring WELCOME from encrypted peer %s with no active session nonce", mac
                )
                return
            self.bridge_mac = mac
            self.device_type = dev_type
            self.connected = True
            self._welcome_event.set()
            logger.info("Mesh WELCOME from %s (type=%d)", mac, self.device_type)
            return

        if cmd == CMD_ID.GET_VIRTUAL_ADDR and len(data) >= 6:
            if not is_backup:
                self.own_vaddr = parse_virtual_addr_cmd(data)
                self._vaddr_event.set()
                logger.info("Assigned own_vAddr=%s", self.own_vaddr.hex())
            return

        if cmd == CMD_ID.BROADCAST_MESHINFO and len(data) >= 10:
            if not is_backup:
                info = parse_mesh_info_cmd(data)
                self.mesh_root_mac = info.root_mac
                self.reported_device_count = info.device_count
                self._notify_listeners("mesh_info", info)
            return

    async def _handle_response(self, mac: str, data: bytes) -> None:
        rsp = data[1]

        if rsp == CMD_ID.CENTRAL_GET_PWD and len(data) == 18:
            # Central mode challenge: 02 20 <enc16>
            try:
                login_cmd = self.crypto.handle_central_login_challenge(mac, data[2:18])
            except AuthenticationError as exc:
                self._auth_error = exc
                self._welcome_event.set()
                return
            await self.transport.send(login_cmd, peer_mac=mac)
            return

        if rsp == CMD_ID.CENTRAL_LOGIN and len(data) >= 3:
            status = data[2]
            if status == 0:
                self.bridge_mac = mac
                self.device_type = DEVICE_TYPE_ENCRYPTED
                self.connected = True
                self._welcome_event.set()
                logger.info("Central Welcome from %s", mac)
            else:
                self._auth_error = AuthenticationError(f"Central login failed (status={status})")
                self._welcome_event.set()
            return

    def _handle_data_event(self, data: bytes) -> None:
        pkt = parse_data_event(data)

        if pkt.channel == CHANNEL.PING_RESPONSE:
            try:
                ping = parse_ping_response(pkt)
            except ProtocolError:
                return
            light = self.lights_by_mac.get(ping.mac)
            if light is None:
                light = OdelicLight(
                    mac=ping.mac,
                    vaddr=ping.vaddr,
                    mesh=self,
                    version_product=ping.version_product,
                    version_major=ping.version_major,
                    version_minor=ping.version_minor,
                    group_new=ping.group_new,
                    name=self._device_names.get(ping.mac),
                )
                self.lights_by_mac[ping.mac] = light
            else:
                self.lights_by_vaddr.pop(light.vaddr, None)
                light.vaddr = ping.vaddr
                light.version_product = ping.version_product
                light.version_major = ping.version_major
                light.version_minor = ping.version_minor
                light.group_new = ping.group_new
            self.lights_by_vaddr[light.vaddr] = light
            self._notify_listeners("light_discovered", light)
            return

        if len(pkt.payload) < 5:
            return
        msg_id = pkt.payload[4]

        if msg_id == MSG_ID.PRODUCT_ID_RESPONSE:
            try:
                prod = parse_product_id_response(pkt)
            except ProtocolError:
                return
            light = self.lights_by_mac.get(prod.mac) or self.lights_by_vaddr.get(prod.vaddr)
            if light is not None:
                light.product_code = prod.product_code
                light.lc615_mode = prod.lc615_mode
                self._notify_listeners("light_updated", light)
            return

        if msg_id == MSG_ID.GROUP_ID_RESPONSE:
            try:
                grp = parse_group_id_response(pkt)
            except ProtocolError:
                return
            light = self.lights_by_vaddr.get(grp.vaddr)
            if light is not None:
                light.group_id = grp.group_id
                self._notify_listeners("light_updated", light)
            waiter = self._group_verify_waiters.get(grp.vaddr)
            if waiter is not None:
                expected_gid, event = waiter
                if grp.group_id == expected_gid:
                    event.set()
            return

        if msg_id in (MSG_ID.STATUS_MAIN, MSG_ID.STATUS_ALT):
            try:
                status = parse_status_response(pkt)
            except ProtocolError:
                return
            light = self.lights_by_vaddr.get(status.vaddr)
            if light is not None:
                light.is_on = status.is_on
                if status.brightness is not None:
                    light.brightness = status.brightness
                if status.color_temp is not None:
                    light.color_temp = status.color_temp
                self._status_replied_macs.add(light.mac)
                self._notify_listeners("status_updated", light)
            else:
                self._notify_listeners("unknown_vaddr", status.vaddr)
            return

    # ------------------------------------------------------------------
    # Discovery & Status Polling
    # ------------------------------------------------------------------

    async def ping_all(self, wait_seconds: float = 2.0) -> list[OdelicLight]:
        """Broadcast ``PING_ALL`` and collect responding lights."""
        await self.send_data_event(build_ping_all(self.own_vaddr))
        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)
        return self.lights

    async def fetch_product_ids(
        self, wait_seconds: float = 1.0, *, only_unknown: bool = False
    ) -> None:
        """Query discovered lights for their product code."""
        targets = (
            [lt for lt in self.lights if lt.product_code == 0] if only_unknown else self.lights
        )
        if not targets:
            return
        for light in targets:
            await self.send_data_event(build_get_product_id(light.vaddr, self.own_vaddr))
            await asyncio.sleep(0.03)
        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)

    async def fetch_group_ids(self, wait_seconds: float = 1.0) -> None:
        """Broadcast ``get_group_id`` to learn each light's stored group ID."""
        await self.send_data_event(build_get_group_id(self.own_vaddr))
        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)

    async def request_status(
        self, destination: bytes = BROADCAST_ADDRESS, wait_seconds: float = 0.0
    ) -> None:
        """Request current on/off, brightness, and color temp status."""
        await self.send_data_event(build_get_status(self.own_vaddr, destination=destination))
        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)

    async def poll_status(self, wait_seconds: float = 1.2) -> tuple[bool, set[str]]:
        """Send a broadcast status request and return ``(any_rx_received, replied_macs)``.

        Useful for detecting silent dead BLE links (``any_rx_received == False``)
        and individual lights whose physical wall switch was turned off
        (absent from ``replied_macs``).
        """
        self._status_replied_macs.clear()
        start = time.monotonic()
        await self.request_status(wait_seconds=wait_seconds)
        any_rx = self.last_rx_time >= start
        return any_rx, set(self._status_replied_macs)

    def mark_all_lights_off(self) -> None:
        """Mark all known lights as off (e.g. when wall power is lost / mesh drops)."""
        for light in self.lights_by_mac.values():
            light.is_on = False

    async def discover(
        self,
        *,
        ping_wait: float = 2.0,
        info_wait: float = 1.0,
        fetch_status: bool = True,
    ) -> list[OdelicLight]:
        """Full discovery sequence: ping -> product IDs -> group IDs -> status."""
        await self.ping_all(wait_seconds=ping_wait)
        if self.lights:
            await self.fetch_product_ids(wait_seconds=info_wait)
            await self.fetch_group_ids(wait_seconds=info_wait)
            if fetch_status:
                await self.request_status(wait_seconds=info_wait)
        return self.lights

    # ------------------------------------------------------------------
    # Lookup Helpers
    # ------------------------------------------------------------------

    def find_light(self, identifier: str) -> OdelicLight | None:
        """Find a light by full MAC address, virtual address hex, or exact friendly name."""
        key = identifier.strip().upper()
        if not key:
            return None
        if key in self.lights_by_mac:
            return self.lights_by_mac[key]
        cleaned = key.replace(":", "").replace("-", "")
        for light in self.lights:
            if light.mac.replace(":", "") == cleaned:
                return light
            if light.vaddr_hex.upper() == cleaned:
                return light
            if light.name and light.name.upper() == key:
                return light
        return None

    # ------------------------------------------------------------------
    # High-level Control Commands
    # ------------------------------------------------------------------

    async def set_all_power(self, on: bool) -> None:
        """Turn ALL lights on the mesh ON or OFF."""
        await self.send_data_event(build_all_power(self.own_vaddr, on))
        for light in self.lights:
            light.is_on = on

    async def set_all_cct(self, brightness: int, color_temp: int = 50) -> None:
        """Set brightness (0..100) and color temperature (0..100) for ALL lights."""
        await self.send_data_event(
            build_light_cct(BROADCAST_ADDRESS, self.own_vaddr, brightness, color_temp)
        )
        for light in self.lights:
            light.is_on = brightness > 0
            if brightness > 0:
                light.brightness = brightness
                light.color_temp = color_temp

    async def set_light_power(
        self, light_vaddr: bytes, on: bool, *, lc615_channel: int = 0
    ) -> None:
        await self.send_data_event(
            build_light_power(light_vaddr, self.own_vaddr, on, lc615_channel=lc615_channel)
        )

    async def set_light_cct(
        self,
        light_vaddr: bytes,
        brightness: int,
        color_temp: int = 50,
        *,
        lc615_channel: int = 0,
    ) -> None:
        await self.send_data_event(
            build_light_cct(
                light_vaddr,
                self.own_vaddr,
                brightness,
                color_temp,
                lc615_channel=lc615_channel,
            )
        )

    async def set_light_nightlight(
        self, light_vaddr: bytes, level: int = 0, *, is_ceiling: bool = False
    ) -> None:
        await self.send_data_event(
            build_light_nightlight(light_vaddr, self.own_vaddr, level=level, is_ceiling=is_ceiling)
        )

    async def set_light_rgb(self, light_vaddr: bytes, r: int, g: int, b: int) -> None:
        await self.send_data_event(build_light_rgb(light_vaddr, self.own_vaddr, r, g, b))

    async def set_light_rgb_loop(self, light_vaddr: bytes, enabled: bool) -> None:
        await self.send_data_event(build_light_rgb_loop(light_vaddr, self.own_vaddr, enabled))

    async def set_group_power(self, group_id: int, on: bool) -> None:
        await self.send_data_event(build_group_power(self.own_vaddr, group_id, on))

    async def set_group_cct(self, group_id: int, brightness: int, color_temp: int = 50) -> None:
        await self.send_data_event(
            build_group_cct(self.own_vaddr, group_id, brightness, color_temp)
        )

    async def set_group_nightlight(
        self, group_id: int, level: int = 0, *, is_ceiling: bool = False
    ) -> None:
        await self.send_data_event(
            build_group_nightlight(self.own_vaddr, group_id, level=level, is_ceiling=is_ceiling)
        )

    async def set_group_rgb(self, group_id: int, r: int, g: int, b: int) -> None:
        await self.send_data_event(build_group_rgb(self.own_vaddr, group_id, r, g, b))

    async def set_group_rgb_loop(self, group_id: int, enabled: bool) -> None:
        await self.send_data_event(build_group_rgb_loop(self.own_vaddr, group_id, enabled))

    def set_device_name(self, mac: str, name: str | None) -> None:
        """Set or clear the friendly name for a light by MAC address."""
        key = mac.strip().upper()
        cleaned = name.strip() if name else ""
        if cleaned:
            self._device_names[key] = cleaned
        else:
            self._device_names.pop(key, None)
        light = self.lights_by_mac.get(key)
        if light is not None:
            light.name = cleaned or None
            self._notify_listeners("light_updated", light)

    def set_group_name(self, group_id: int, name: str | None) -> None:
        """Set or clear the friendly name for a group ID."""
        cleaned = name.strip() if name else ""
        if cleaned:
            self._group_names[group_id] = cleaned
        else:
            self._group_names.pop(group_id, None)
        self._notify_listeners("light_updated", group_id)

    def get_group_name(self, group_id: int) -> str | None:
        """Return the configured friendly name for ``group_id``, if any."""
        return self._group_names.get(group_id)

    async def identify_light(
        self,
        light_vaddr: bytes,
        *,
        cycles: int = 2,
        interval: float = 0.6,
    ) -> None:
        """Blink a single light ``cycles`` times to identify it physically, then restore power."""
        light = self.lights_by_vaddr.get(light_vaddr)
        originally_on = light is None or light.is_on is not False
        first_state = not originally_on
        total = max(1, cycles)
        for idx in range(total):
            await self.set_light_power(light_vaddr, first_state)
            if light is not None:
                light.is_on = first_state
                self._notify_listeners("status_updated", light)
            await asyncio.sleep(interval)
            await self.set_light_power(light_vaddr, originally_on)
            if light is not None:
                light.is_on = originally_on
                self._notify_listeners("status_updated", light)
            if idx < total - 1:
                await asyncio.sleep(interval)

    async def identify_group(
        self,
        group_id: int,
        *,
        cycles: int = 2,
        interval: float = 0.6,
    ) -> None:
        """Blink all lights in ``group_id`` ``cycles`` times, then restore power."""
        grp = self.groups.get(group_id)
        originally_on = grp is None or grp.is_on is not False
        first_state = not originally_on
        total = max(1, cycles)
        for idx in range(total):
            await self.set_group_power(group_id, first_state)
            if grp is not None:
                for light in grp.lights:
                    light.is_on = first_state
                self._notify_listeners("status_updated", grp)
            await asyncio.sleep(interval)
            await self.set_group_power(group_id, originally_on)
            if grp is not None:
                for light in grp.lights:
                    light.is_on = originally_on
                self._notify_listeners("status_updated", grp)
            if idx < total - 1:
                await asyncio.sleep(interval)

    async def assign_light_to_group(
        self,
        light_vaddr: bytes,
        group_id: int,
        *,
        verify: bool = False,
        verify_timeout: float = 2.0,
    ) -> bool:
        """Assign a light to ``group_id`` (0..254, or 255 to ungroup).

        When ``verify=True``, sends a unicast ``get_group_id`` (``0xD0 0x01``)
        and waits up to ``verify_timeout`` seconds for the light's ``0xD7 0x11``
        reply confirming the new group ID.
        """
        wait_event: asyncio.Event | None = None
        if verify:
            wait_event = asyncio.Event()
            self._group_verify_waiters[light_vaddr] = (group_id, wait_event)

        try:
            await self.send_data_event(build_group_assign(light_vaddr, self.own_vaddr, group_id))
            light = self.lights_by_vaddr.get(light_vaddr)
            if light is not None:
                light.group_id = group_id
                self._notify_listeners("light_updated", light)

            if not verify or wait_event is None:
                return True

            await asyncio.sleep(0.05)
            await self.send_data_event(build_get_group_id(self.own_vaddr, destination=light_vaddr))
            try:
                await asyncio.wait_for(wait_event.wait(), timeout=verify_timeout)
                return True
            except TimeoutError:
                return False
        finally:
            if verify:
                self._group_verify_waiters.pop(light_vaddr, None)

    async def assign_lights_to_group(
        self,
        light_vaddrs: Sequence[bytes],
        group_id: int,
        *,
        verify: bool = False,
        verify_timeout: float = 2.0,
        delay: float = 0.05,
    ) -> dict[bytes, bool]:
        """Batch-assign multiple lights to ``group_id`` in a single BLE session.

        Uses 50ms inter-device pacing to avoid saturating the mesh bridge.
        """
        results: dict[bytes, bool] = {}
        for idx, vaddr in enumerate(light_vaddrs):
            results[vaddr] = await self.assign_light_to_group(
                vaddr, group_id, verify=verify, verify_timeout=verify_timeout
            )
            if delay > 0 and idx < len(light_vaddrs) - 1:
                await asyncio.sleep(delay)
        return results

    async def remove_light_from_group(self, light_vaddr: bytes, group_id: int) -> None:
        await self.send_data_event(build_group_remove(light_vaddr, self.own_vaddr, group_id))
        light = self.lights_by_vaddr.get(light_vaddr)
        if light is not None:
            light.group_id = 255
            self._notify_listeners("light_updated", light)

    async def save_scene(self, scene_id: int, destination: bytes = BROADCAST_ADDRESS) -> None:
        await self.send_data_event(
            build_scene_save(self.own_vaddr, scene_id, destination=destination)
        )

    async def recall_scene(self, scene_id: int, destination: bytes = BROADCAST_ADDRESS) -> None:
        await self.send_data_event(
            build_scene_recall(self.own_vaddr, scene_id, destination=destination)
        )
