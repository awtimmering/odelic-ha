"""BLE transport abstraction and backends for Odelic mesh communication.

Odelic BLE Mesh uses two distinct BLE roles:

1. **Peripheral Mode (Default — standard BLE mesh lights)**
   The controller (Linux / Home Assistant host) acts as a BLE GATT
   Server (``FFD0`` / ``FFD1`` / ``FFD2``) and broadcasts connectable
   ``ADV_PHONE`` (``0x05``) manufacturer advertisements. A nearby Odelic light
   acts as BLE Central and connects *to* us, bridging the entire mesh.

   Backend provided:
   - :class:`BlueZPeripheralTransport`: Native Linux BlueZ D-Bus GATT Server +
     LE Advertisement via ``dbus-fast`` (works on Linux & Home Assistant OS).

2. **Central Mode (Connectable lights / BLE dongles)**
   The controller acts as BLE Central via ``bleak`` and connects to a
   connectable Odelic light or BLE dongle exposing UUIDs
   ``9e5d1e47-5c13-43a0-8635-82adffc0386f`` (service), ``...ffc1...`` (write),
   ``...ffc2...`` (notify).

   Backend provided:
   - :class:`CentralTransport`: Cross-platform ``bleak`` GATT client with
     MTU segmentation support.

3. **Testing**
   - :class:`MockTransport`: In-memory transport for deterministic unit tests.
"""

# Note: Do NOT enable `from __future__ import annotations` in this module —
# `dbus-fast` inspects raw runtime `__annotations__` strings (e.g. `"ay"`, `"a{sv}"`)
# on `ServiceInterface` methods/properties, and PEP 563 stringification double-quotes
# them and turns `-> None` into `"None"`, causing `TypeError` at class definition time.

import abc
import asyncio
import logging
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from .exceptions import BLEError, MeshConnectionError, UnsupportedTransportError
from .protocol import (
    CENTRAL_UUID,
    CMD_ID,
    COMPANY_ID_PHONE,
    PACKET_TYPE,
    PERIPHERAL_UUID,
)

logger = logging.getLogger(__name__)

RxCallback = Callable[[str, bytes], Awaitable[None] | None]
ConnectionCallback = Callable[[str, bool], Awaitable[None] | None]


class MeshTransport(abc.ABC):
    """Abstract BLE transport layer used by :class:`OdelicMesh`."""

    is_peripheral: bool = True
    supports_targeted_notify: bool = True

    def __init__(self) -> None:
        self._rx_handler: RxCallback | None = None
        self._conn_handler: ConnectionCallback | None = None

    def set_rx_handler(self, handler: RxCallback) -> None:
        self._rx_handler = handler

    def set_connection_handler(self, handler: ConnectionCallback) -> None:
        self._conn_handler = handler

    async def _emit_rx(self, peer_mac: str, data: bytes) -> None:
        if self._rx_handler is not None:
            res = self._rx_handler(peer_mac, data)
            if asyncio.iscoroutine(res):
                await res

    async def _emit_connection(self, peer_mac: str, connected: bool) -> None:
        if self._conn_handler is not None:
            res = self._conn_handler(peer_mac, connected)
            if asyncio.iscoroutine(res):
                await res

    @abc.abstractmethod
    async def start(self, adv_manufacturer_data: bytes | None = None) -> None:
        """Start the transport (register GATT server & advertise, or connect)."""

    @abc.abstractmethod
    async def stop_advertising(self) -> None:
        """Stop advertising (peripheral mode) while keeping GATT connections alive."""

    @abc.abstractmethod
    async def start_advertising(
        self, adv_manufacturer_data: bytes, *, connectable: bool = True
    ) -> None:
        """Start or update BLE manufacturer advertisement (company ID 0x0000)."""

    @abc.abstractmethod
    async def send(self, data: bytes, peer_mac: str | None = None) -> None:
        """Send a raw BLE mesh PDU to the active peer (or specific peer MAC)."""

    @abc.abstractmethod
    async def stop(self) -> None:
        """Tear down advertising, connections, and transport resources."""

    async def reset_session(self) -> None:
        """Reset per-connection transport state between reconnect attempts.

        By default performs a full :meth:`stop`. Peripheral servers such as BlueZ
        override this to stop advertising without unregistering their GATT
        application, preventing BlueZ's monotonic 16-bit GATT handle space
        (``db->last_handle``) from exhausting after long disconnected periods.
        """
        await self.stop()


# ---------------------------------------------------------------------------
# BlueZ D-Bus Peripheral Transport (Linux / Raspberry Pi / Home Assistant)
# ---------------------------------------------------------------------------


class BlueZPeripheralTransport(MeshTransport):
    """Linux BlueZ D-Bus Peripheral transport using ``dbus-fast``.

    Registers:
    - ``org.bluez.GattApplication1`` with service ``0000ffd0-...``,
      characteristic ``0000ffd1-...`` (read, write, write-without-response) and
      characteristic ``0000ffd2-...`` (read, notify).
    - ``org.bluez.LEAdvertisement1`` with ``ManufacturerData = {0x0000: payload}``.
    """

    is_peripheral = True
    # BlueZ PropertiesChanged broadcasts notifications to all subscribed peers;
    # sending backup-peer commands like SET_LINK (01 10) would also hit the primary bridge.
    supports_targeted_notify = False
    _APP_PATH = "/net/odelic/mesh"
    _SERVICE_PATH = "/net/odelic/mesh/service0"
    _CHAR_WRITE_PATH = "/net/odelic/mesh/service0/char0"
    _CHAR_NOTIFY_PATH = "/net/odelic/mesh/service0/char1"
    _ADV_PATH = "/net/odelic/mesh/advertisement0"

    def __init__(self, adapter: str = "hci0") -> None:
        super().__init__()
        self._adapter = adapter
        self._bus: Any = None
        self._adapter_path = f"/org/bluez/{adapter}"
        self._gatt_manager: Any = None
        self._adv_manager: Any = None
        self._notify_char: Any = None
        self._adv_registered = False
        self._gatt_registered = False
        self._adv_obj: Any = None
        self._bluez_owner: str | None = None
        self._exported: list[tuple[str, Any]] = []
        self._session_id: int = 0
        self._last_peer_mac: str = "00:00:00:00:00:00"
        self._connected_peers: set[str] = set()
        self._notify_enabled = False

    async def _safe_emit_connection(self, peer_mac: str, connected: bool) -> None:
        try:
            await self._emit_connection(peer_mac, connected)
        except Exception:
            logger.debug("Error in connection handler for %s", peer_mac, exc_info=True)

    def _parse_device_mac(self, options: dict[str, Any]) -> str:
        dev_var = options.get("device")
        dev_path = dev_var.value if hasattr(dev_var, "value") else str(dev_var or "")
        # BlueZ device paths look like /org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF
        if "dev_" in dev_path:
            tail = dev_path.split("dev_", 1)[1]
            return tail.replace("_", ":").upper()
        return self._last_peer_mac

    def _build_gatt_interfaces(self, session_id: int | None = None) -> tuple[Any, Any, Any, Any]:
        """Build ``dbus-fast`` BlueZ GATT Server interfaces (ObjectManager, Service, Chars)."""
        from dbus_fast import Variant
        from dbus_fast.service import PropertyAccess, ServiceInterface, dbus_property, method

        transport = self

        def _is_stale() -> bool:
            return session_id is not None and transport._session_id != session_id

        class _ObjectManager(ServiceInterface):
            def __init__(self, managed: dict[str, list[ServiceInterface]]) -> None:
                super().__init__("org.freedesktop.DBus.ObjectManager")
                self._managed = managed

            @method()
            def GetManagedObjects(self) -> "a{oa{sa{sv}}}":  # type: ignore[name-defined]  # noqa: F821
                result: dict[str, dict[str, dict[str, Any]]] = {}
                for path, ifaces in self._managed.items():
                    result[path] = {}
                    for iface in ifaces:
                        props: dict[str, Any] = {}
                        for prop_obj in ServiceInterface._get_properties(iface):
                            val = getattr(iface, prop_obj.name)
                            props[prop_obj.name] = Variant(prop_obj.signature, val)
                        result[path][iface.name] = props
                return result

        class _GattService(ServiceInterface):
            def __init__(self) -> None:
                super().__init__("org.bluez.GattService1")

            @dbus_property(access=PropertyAccess.READ)
            def UUID(self) -> "s":  # type: ignore[name-defined]  # noqa: F821
                return PERIPHERAL_UUID.SERVICE

            @dbus_property(access=PropertyAccess.READ)
            def Primary(self) -> "b":  # type: ignore[name-defined]  # noqa: F821
                return True

        class _WriteCharacteristic(ServiceInterface):
            def __init__(self) -> None:
                super().__init__("org.bluez.GattCharacteristic1")
                self._value = bytes([0x44])

            @dbus_property(access=PropertyAccess.READ)
            def UUID(self) -> "s":  # type: ignore[name-defined]  # noqa: F821
                return PERIPHERAL_UUID.WRITE_READ

            @dbus_property(access=PropertyAccess.READ)
            def Service(self) -> "o":  # type: ignore[name-defined]  # noqa: F821
                return transport._SERVICE_PATH

            @dbus_property(access=PropertyAccess.READ)
            def Flags(self) -> "as":  # type: ignore[name-defined]  # noqa: F821
                return ["read", "write", "write-without-response"]

            @method()
            def ReadValue(self, options: "a{sv}") -> "ay":  # type: ignore[name-defined]  # noqa: F821
                return self._value

            @method()
            async def WriteValue(self, value: "ay", options: "a{sv}") -> None:  # type: ignore[name-defined]  # noqa: F821
                if _is_stale():
                    logger.debug("Ignoring WriteValue on stale BlueZ GATT session")
                    return
                peer_mac = transport._parse_device_mac(options)
                transport._last_peer_mac = peer_mac
                transport._connected_peers.add(peer_mac)
                try:
                    await transport._emit_rx(peer_mac, bytes(value))
                except BLEError as exc:
                    if _is_stale() or transport._notify_char is None:
                        logger.debug("Ignoring WriteValue BLEError during teardown: %s", exc)
                    else:
                        logger.warning("BlueZ WriteValue handler failed for %s: %s", peer_mac, exc)
                except Exception:
                    logger.exception(
                        "Unhandled exception in BlueZ WriteValue handler for %s", peer_mac
                    )

        class _NotifyCharacteristic(ServiceInterface):
            def __init__(self) -> None:
                super().__init__("org.bluez.GattCharacteristic1")
                self._value = bytes([0x66])

            @dbus_property(access=PropertyAccess.READ)
            def UUID(self) -> "s":  # type: ignore[name-defined]  # noqa: F821
                return PERIPHERAL_UUID.NOTIFY

            @dbus_property(access=PropertyAccess.READ)
            def Service(self) -> "o":  # type: ignore[name-defined]  # noqa: F821
                return transport._SERVICE_PATH

            @dbus_property(access=PropertyAccess.READ)
            def Flags(self) -> "as":  # type: ignore[name-defined]  # noqa: F821
                return ["read", "notify"]

            @dbus_property(access=PropertyAccess.READ)
            def Value(self) -> "ay":  # type: ignore[name-defined]  # noqa: F821
                return self._value

            @method()
            def ReadValue(self, options: "a{sv}") -> "ay":  # type: ignore[name-defined]  # noqa: F821
                return self._value

            @method()
            def StartNotify(self) -> None:
                if _is_stale():
                    return
                transport._notify_enabled = True
                logger.debug("BlueZ peer subscribed to FFD2 notifications")

            @method()
            def StopNotify(self) -> None:
                if _is_stale():
                    return
                was_enabled = transport._notify_enabled
                transport._notify_enabled = False
                logger.debug("BlueZ peer unsubscribed from FFD2 notifications")
                if was_enabled and transport._bus is not None:
                    peers = set(transport._connected_peers)
                    peers.add(transport._last_peer_mac)
                    transport._connected_peers.clear()
                    try:
                        loop = asyncio.get_running_loop()
                        for mac in peers:
                            loop.create_task(transport._safe_emit_connection(mac, False))
                    except RuntimeError:
                        pass

            def notify(self, data: bytes) -> None:
                self._value = data
                self.emit_properties_changed({"Value": data})

        service = _GattService()
        write_char = _WriteCharacteristic()
        notify_char = _NotifyCharacteristic()
        managed = {
            self._SERVICE_PATH: [service],
            self._CHAR_WRITE_PATH: [write_char],
            self._CHAR_NOTIFY_PATH: [notify_char],
        }
        obj_mgr = _ObjectManager(managed)
        return obj_mgr, service, write_char, notify_char

    def _build_advertisement(
        self,
        adv_manufacturer_data: bytes,
        *,
        connectable: bool = True,
        session_id: int | None = None,
    ) -> Any:
        """Build ``dbus-fast`` BlueZ ``LEAdvertisement1`` interface."""
        from dbus_fast import Variant
        from dbus_fast.service import PropertyAccess, ServiceInterface, dbus_property, method

        transport = self

        class _Advertisement(ServiceInterface):
            def __init__(self, mfg_payload: bytes, is_conn: bool) -> None:
                super().__init__("org.bluez.LEAdvertisement1")
                self._mfg = {COMPANY_ID_PHONE: Variant("ay", mfg_payload)}
                self._type = "peripheral" if is_conn else "broadcast"
                self._discoverable = is_conn

            @dbus_property(access=PropertyAccess.READ)
            def Type(self) -> "s":  # type: ignore[name-defined]  # noqa: F821
                return self._type

            @dbus_property(access=PropertyAccess.READ)
            def ManufacturerData(self) -> "a{qv}":  # type: ignore[name-defined]  # noqa: F821
                return self._mfg

            @dbus_property(access=PropertyAccess.READ)
            def Discoverable(self) -> "b":  # type: ignore[name-defined]  # noqa: F821
                return self._discoverable

            @method()
            def Release(self) -> None:
                logger.debug("BlueZ LEAdvertisement1 released")
                if (
                    session_id is None or transport._session_id == session_id
                ) and transport._adv_obj is self:
                    transport._adv_registered = False

        return _Advertisement(adv_manufacturer_data, connectable)

    async def _get_bluez_owner(self, bus: Any) -> str | None:
        """Return the D-Bus unique name currently owning ``org.bluez``, or None."""
        from dbus_fast import Message, MessageType

        call_fn = getattr(bus, "call", None)
        if call_fn is None:
            return None
        reply = await call_fn(
            Message(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member="GetNameOwner",
                signature="s",
                body=["org.bluez"],
            )
        )
        if reply is not None and reply.message_type == MessageType.METHOD_RETURN and reply.body:
            return str(reply.body[0])
        return None

    async def start(self, adv_manufacturer_data: bytes | None = None) -> None:
        if sys.platform != "linux":
            raise UnsupportedTransportError("BlueZPeripheralTransport requires Linux")
        try:
            from dbus_fast import BusType
            from dbus_fast.aio import MessageBus
        except ImportError as exc:
            raise UnsupportedTransportError(
                "dbus-fast is required for BlueZPeripheralTransport"
            ) from exc

        # Reuse an already-registered GATT application across reconnect attempts.
        # BlueZ's gatt_db_insert_service() monotonically increments a 16-bit
        # last_handle that is never reclaimed on UnregisterApplication while
        # built-in services exist, so churning RegisterApplication/UnregisterApplication
        # during overnight wall-switch reconnect loops eventually hits UINT16_MAX
        # and fails permanently with "Failed to create entry in database".
        #
        # Verify the unique D-Bus owner of org.bluez is unchanged so a bluetoothd
        # restart (which keeps dbus-daemon connected and would silently accept
        # RegisterAdvertisement without our GATT service!) forces a clean rebuild.
        bus_connected = self._bus is not None and getattr(self._bus, "connected", True)
        if bus_connected and self._gatt_registered and self._adv_manager is not None:
            try:
                current_owner = await self._get_bluez_owner(self._bus)
            except Exception as exc:
                logger.debug("Failed to query org.bluez owner (%s); rebuilding D-Bus session", exc)
                current_owner = None

            if self._bluez_owner is not None and current_owner == self._bluez_owner:
                self._connected_peers.clear()
                if self._notify_char is not None and not self._notify_enabled:
                    self._notify_char._value = bytes([0x66])
                if adv_manufacturer_data is None:
                    return
                try:
                    await self.start_advertising(adv_manufacturer_data, connectable=True)
                    return
                except Exception as exc:
                    logger.debug(
                        "BlueZ GATT session reuse failed during advertising (%s); rebuilding D-Bus session",
                        exc,
                    )
            else:
                logger.info(
                    "BlueZ daemon owner changed (%s -> %s); rebuilding GATT session",
                    self._bluez_owner,
                    current_owner,
                )

        # Never leak an existing/stale D-Bus connection / GATT app / Advertisement
        if self._bus is not None:
            await self.stop()

        self._session_id += 1
        session_id = self._session_id
        obj_mgr, service, write_char, notify_char = self._build_gatt_interfaces(session_id)

        try:
            self._bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
            self._bluez_owner = await self._get_bluez_owner(self._bus)
            introspection = await self._bus.introspect("org.bluez", self._adapter_path)
            proxy = self._bus.get_proxy_object("org.bluez", self._adapter_path, introspection)
            self._gatt_manager = proxy.get_interface("org.bluez.GattManager1")
            self._adv_manager = proxy.get_interface("org.bluez.LEAdvertisingManager1")
        except Exception as exc:
            await self.stop()
            raise BLEError(
                f"Failed to connect to BlueZ on {self._adapter_path}. "
                "Ensure bluetoothd is running and the Bluetooth adapter is powered on."
            ) from exc

        try:
            self._notify_char = notify_char
            exported = [
                (self._APP_PATH, obj_mgr),
                (self._SERVICE_PATH, service),
                (self._CHAR_WRITE_PATH, write_char),
                (self._CHAR_NOTIFY_PATH, notify_char),
            ]
            for path, iface in exported:
                self._bus.export(path, iface)
            self._exported = exported

            await self._gatt_manager.call_register_application(self._APP_PATH, {})
            self._gatt_registered = True

            if adv_manufacturer_data is not None:
                await self.start_advertising(adv_manufacturer_data, connectable=True)
        except BaseException:
            await self.stop()
            raise

    async def start_advertising(
        self, adv_manufacturer_data: bytes, *, connectable: bool = True
    ) -> None:
        if self._bus is None or self._adv_manager is None:
            raise BLEError("BlueZPeripheralTransport is not started")

        await self.stop_advertising()

        adv_obj = self._build_advertisement(
            adv_manufacturer_data,
            connectable=connectable,
            session_id=self._session_id,
        )
        self._bus.export(self._ADV_PATH, adv_obj)
        self._adv_obj = adv_obj
        try:
            await self._adv_manager.call_register_advertisement(self._ADV_PATH, {})
            self._adv_registered = True
        except BaseException:
            self._adv_registered = False
            try:
                self._bus.unexport(self._ADV_PATH, adv_obj)
            except Exception:
                pass
            self._adv_obj = None
            raise

    async def stop_advertising(self) -> None:
        if self._adv_registered and self._adv_manager is not None:
            try:
                await self._adv_manager.call_unregister_advertisement(self._ADV_PATH)
            except Exception:
                logger.debug("Ignoring unregister_advertisement error", exc_info=True)
            self._adv_registered = False
        if self._adv_obj is not None and self._bus is not None:
            try:
                self._bus.unexport(self._ADV_PATH, self._adv_obj)
            except Exception:
                pass
            self._adv_obj = None

    async def reset_session(self) -> None:
        """Stop advertising and clear peer tracking while keeping the GATT app registered."""
        await self.stop_advertising()
        self._connected_peers.clear()
        # Do not clear _notify_enabled here: BlueZ owns CCCD subscription state
        # via StartNotify/StopNotify, and clearing it while a peer is still
        # subscribed would suppress its subsequent StopNotify disconnect event.
        if self._notify_char is not None and not self._notify_enabled:
            self._notify_char._value = bytes([0x66])

    async def send(self, data: bytes, peer_mac: str | None = None) -> None:
        if self._bus is None or not getattr(self._bus, "connected", True):
            raise MeshConnectionError("BlueZ D-Bus connection lost")
        if self._notify_char is None:
            raise BLEError("GATT server is not running")
        self._notify_char.notify(data)

    async def stop(self) -> None:
        # Invalidate callbacks immediately so in-flight D-Bus messages on the dying bus are ignored
        self._session_id += 1
        bus = self._bus
        gatt_manager = self._gatt_manager
        was_gatt_registered = self._gatt_registered
        exported = list(self._exported)

        try:
            await self.stop_advertising()
            if was_gatt_registered and gatt_manager is not None:
                try:
                    await gatt_manager.call_unregister_application(self._APP_PATH)
                except Exception:
                    logger.debug("Ignoring unregister_application error", exc_info=True)
        finally:
            self._gatt_registered = False
            self._adv_registered = False
            self._gatt_manager = None
            self._adv_manager = None
            self._notify_char = None
            self._adv_obj = None
            self._bluez_owner = None
            self._exported.clear()
            self._connected_peers.clear()
            self._notify_enabled = False
            self._bus = None
            if bus is not None:
                for path, iface in exported:
                    try:
                        bus.unexport(path, iface)
                    except Exception:
                        pass
                try:
                    bus.disconnect()
                except Exception:
                    logger.debug("Ignoring D-Bus disconnect error", exc_info=True)


# ---------------------------------------------------------------------------
# Central Mode Transport (Bleak — for connectable lights / BLE dongles)
# ---------------------------------------------------------------------------


class CentralTransport(MeshTransport):
    """Cross-platform ``bleak`` GATT client for connectable Central mode."""

    is_peripheral = False

    def __init__(self, device_address: str, mtu: int = 20) -> None:
        super().__init__()
        self._address = device_address.upper()
        self._mtu = mtu
        self._client: Any = None
        self._tasks: set[asyncio.Task[None]] = set()

    async def start(self, adv_manufacturer_data: bytes | None = None) -> None:
        from bleak import BleakClient

        if self._client is not None:
            await self.stop()

        client = BleakClient(self._address)
        try:
            await client.connect()
        except Exception as exc:
            raise MeshConnectionError(f"Failed to connect to {self._address}: {exc}") from exc

        self._client = client
        if hasattr(client, "mtu_size") and client.mtu_size:
            self._mtu = max(20, client.mtu_size - 3)

        def _on_notify(_char: Any, data: bytearray) -> None:
            task = asyncio.create_task(self._emit_rx(self._address, bytes(data)))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        await client.start_notify(CENTRAL_UUID.NOTIFY, _on_notify)
        await self._emit_connection(self._address, True)

    async def start_advertising(
        self, adv_manufacturer_data: bytes, *, connectable: bool = True
    ) -> None:
        raise UnsupportedTransportError("CentralTransport does not advertise")

    async def stop_advertising(self) -> None:
        return None

    async def send(self, data: bytes, peer_mac: str | None = None) -> None:
        if self._client is None or not self._client.is_connected:
            raise BLEError("CentralTransport is not connected")

        # Split payloads exceeding the active ATT MTU into sequenced segments
        if len(data) <= self._mtu:
            await self._client.write_gatt_char(CENTRAL_UUID.WRITE, data, response=True)
            return

        chunk_size = max(1, self._mtu - 3)
        chunks = [data[i : i + chunk_size] for i in range(0, len(data), chunk_size)]
        total = len(chunks)
        for idx, chunk in enumerate(chunks, start=1):
            seq = ((total & 0x0F) << 4) | (idx & 0x0F)
            frame = bytes([PACKET_TYPE.CMD, CMD_ID.SEND_SEGMENT, seq]) + chunk
            await self._client.write_gatt_char(CENTRAL_UUID.WRITE, frame, response=True)
            await asyncio.sleep(0.015)

    async def stop(self) -> None:
        if self._client is not None:
            try:
                if self._client.is_connected:
                    await self._client.stop_notify(CENTRAL_UUID.NOTIFY)
                    await self._client.disconnect()
            except Exception:
                pass
            self._client = None
        await self._emit_connection(self._address, False)


# ---------------------------------------------------------------------------
# In-Memory Mock Transport (Unit Tests)
# ---------------------------------------------------------------------------


class MockTransport(MeshTransport):
    """In-memory mock transport for deterministic unit tests."""

    def __init__(self, *, is_peripheral: bool = True) -> None:
        super().__init__()
        self.is_peripheral = is_peripheral
        self.started = False
        self.advertising = False
        self.adv_payload: bytes | None = None
        self.sent_packets: list[tuple[str | None, bytes]] = []
        self._auto_responder: Callable[[bytes, str | None], Awaitable[None] | None] | None = None

    def set_auto_responder(
        self, responder: Callable[[bytes, str | None], Awaitable[None] | None]
    ) -> None:
        self._auto_responder = responder

    async def start(self, adv_manufacturer_data: bytes | None = None) -> None:
        self.started = True
        if adv_manufacturer_data is not None:
            await self.start_advertising(adv_manufacturer_data, connectable=True)

    async def start_advertising(
        self, adv_manufacturer_data: bytes, *, connectable: bool = True
    ) -> None:
        self.advertising = True
        self.adv_payload = adv_manufacturer_data

    async def stop_advertising(self) -> None:
        self.advertising = False

    async def send(self, data: bytes, peer_mac: str | None = None) -> None:
        self.sent_packets.append((peer_mac, data))
        if self._auto_responder is not None:
            res = self._auto_responder(data, peer_mac)
            if asyncio.iscoroutine(res):
                await res

    async def inject_rx(self, peer_mac: str, data: bytes) -> None:
        """Simulate receiving a GATT write/notification from a light."""
        await self._emit_rx(peer_mac, data)

    async def inject_connection(self, peer_mac: str, connected: bool) -> None:
        await self._emit_connection(peer_mac, connected)

    async def stop(self) -> None:
        self.advertising = False
        self.started = False


def create_transport(
    transport_name: str,
    *,
    adapter: str = "hci0",
    central_address: str | None = None,
) -> MeshTransport:
    """Instantiate a transport backend by name (``bluez``, ``central``)."""
    name = transport_name.lower().strip()
    if name == "bluez":
        return BlueZPeripheralTransport(adapter=adapter)
    if name == "central":
        if not central_address:
            raise UnsupportedTransportError(
                "Central transport requires a target device MAC address"
            )
        return CentralTransport(device_address=central_address)
    raise UnsupportedTransportError(f"Unknown transport: {transport_name!r}")
