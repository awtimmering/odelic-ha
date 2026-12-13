"""Async integration tests for OdelicMesh, OdelicLight, and OdelicGroup."""

import asyncio
import sys
from typing import Any

import pytest

from custom_components.odelic.odelic_lib.crypto import OdelicCrypto
from custom_components.odelic.odelic_lib.exceptions import AuthenticationError, MeshConnectionError
from custom_components.odelic.odelic_lib.mesh import (
    DEVICE_TYPE_ENCRYPTED,
    DEVICE_TYPE_STANDARD,
    OdelicMesh,
)
from custom_components.odelic.odelic_lib.protocol import (
    CMD_ID,
    EXIT_CMD,
    PACKET_TYPE,
    PERIPHERAL_UUID,
    SET_LINK_CMD,
    build_password_response,
    build_phone_advertisement,
    parse_data_event,
)
from custom_components.odelic.odelic_lib.transport import BlueZPeripheralTransport, MockTransport
from tests.conftest import (
    SAMPLE_CLIENT_ID,
    SAMPLE_HOME_ID,
    SAMPLE_PASSWORD,
    build_simulated_mesh,
)


class TestStandardPeripheralHandshakeAndControl:
    @pytest.mark.asyncio
    async def test_full_session_and_discovery(self):
        mesh, transport = build_simulated_mesh()
        bridge_mac = "AA:BB:CC:00:00:01"

        connect_task = asyncio.create_task(mesh.connect(timeout=5.0))
        await asyncio.sleep(0.02)

        assert transport.advertising is True
        assert transport.adv_payload == build_phone_advertisement(SAMPLE_HOME_ID, SAMPLE_CLIENT_ID)

        await transport.inject_rx(
            bridge_mac, bytes([0x01, 0x00]) + SAMPLE_HOME_ID.to_bytes(4, "little")
        )
        await connect_task

        assert mesh.connected is True
        assert mesh.bridge_mac == bridge_mac
        assert mesh.device_type == DEVICE_TYPE_STANDARD
        assert mesh.own_vaddr.hex() == "65000000"
        assert transport.advertising is False

        # Backup light connects -> receives SET_LINK (01 10) after WELCOME
        backup_mac = "AA:BB:CC:00:00:02"
        await transport.inject_rx(
            backup_mac, bytes([0x01, 0x00]) + SAMPLE_HOME_ID.to_bytes(4, "little")
        )
        await transport.inject_rx(backup_mac, bytes([0x01, 0x01]))
        assert (backup_mac, SET_LINK_CMD) in transport.sent_packets

        lights = await mesh.discover(ping_wait=0.05, info_wait=0.05, fetch_status=True)
        assert len(lights) == 4
        assert set(mesh.groups.keys()) == {1, 2}

        rgb_light = mesh.find_light("AA:BB:CC:00:00:02")
        assert rgb_light is not None
        assert rgb_light.product_code == 0x28
        assert rgb_light.supports_rgb is True
        assert rgb_light.group_id == 1

        cct_light = mesh.find_light("01000000")
        assert cct_light is not None
        assert cct_light.mac == "AA:BB:CC:00:00:01"
        assert cct_light.group_new is True
        assert mesh.find_light("") is None
        assert mesh.find_light("1") is None

        transport.sent_packets.clear()
        grp1 = mesh.groups[1]
        await grp1.set_state(brightness=60, color_temp=60)
        assert transport.sent_packets[-1][1].hex() == "03ffffffff2065000000c10c0800000000000001"

        await mesh.set_all_power(False)
        assert transport.sent_packets[-1][1].hex() == "03ffffffff2a65000000c000323200000000"
        await mesh.set_all_power(True)
        assert transport.sent_packets[-1][1].hex() == "03ffffffff2a65000000c000373700000000"

        await rgb_light.set_group(2)
        assert rgb_light.group_id == 2
        assert transport.sent_packets[-1][1].hex() == "030200000020650000003000000000000002"

        await mesh.disconnect()
        assert any(pkt == EXIT_CMD for _, pkt in transport.sent_packets)
        assert mesh.connected is False


class TestEncryptedAndTransportModes:
    @pytest.mark.asyncio
    async def test_encrypted_peripheral_session(self):
        transport = MockTransport(is_peripheral=True)
        mesh = OdelicMesh(SAMPLE_HOME_ID, SAMPLE_PASSWORD, transport)
        peer_crypto = OdelicCrypto(SAMPLE_HOME_ID, SAMPLE_PASSWORD)
        mac = "AA:BB:CC:DD:EE:01"
        nonce = bytes.fromhex("cafebabe")
        peer_crypto.register_device_nonce(mac, nonce)
        own_vaddr = bytes.fromhex("11000000")

        async def _responder(data: bytes, _peer: str | None) -> None:
            if data[:2] == b"\x02\x19":
                dec = peer_crypto.decrypt_login_block(data[2:])
                assert dec[:4] == SAMPLE_HOME_ID.to_bytes(4, "little")
                assert dec[4:8] == SAMPLE_PASSWORD.encode("ascii")
                assert dec[8:12] == nonce
                await transport.inject_rx(mac, bytes([PACKET_TYPE.CMD, CMD_ID.WELCOME]))
                await transport.inject_rx(
                    mac, bytes([PACKET_TYPE.CMD, CMD_ID.GET_VIRTUAL_ADDR]) + own_vaddr
                )

        transport.set_auto_responder(_responder)
        connect_task = asyncio.create_task(mesh.connect(timeout=5.0))
        await asyncio.sleep(0.02)

        challenge = peer_crypto.encrypt_login_block(
            SAMPLE_HOME_ID.to_bytes(4, "little") + nonce + bytes(8)
        )
        await transport.inject_rx(
            mac, bytes([PACKET_TYPE.CMD, CMD_ID.PERIPHERAL_LOGIN]) + challenge
        )
        await connect_task

        assert mesh.connected is True
        assert mesh.device_type == DEVICE_TYPE_ENCRYPTED

        transport.sent_packets.clear()
        await mesh.set_all_power(True)
        wire = transport.sent_packets[-1][1]
        assert wire[0] == 0x06
        plain = peer_crypto.decrypt_mesh_packet(mac, wire)
        assert plain.hex() == "03ffffffff2a11000000c000373700000000"

        mac_rev = bytes(reversed(bytes.fromhex(mac.replace(":", ""))))
        ping_plain = b"\x03\x11\x00\x00\x00\xff" + mac_rev + b"\x05\x00\x00\x00\x3f\x00\x01\x0b"
        ping_wire = peer_crypto.encrypt_mesh_packet(mac, ping_plain)
        await transport.inject_rx(mac, ping_wire)
        assert mac in mesh.lights_by_mac
        assert mesh.lights_by_mac[mac].vaddr.hex() == "05000000"

    @pytest.mark.asyncio
    async def test_central_mode_encrypted_handshake_and_auth_error(self):
        transport = MockTransport(is_peripheral=False)
        mesh = OdelicMesh(SAMPLE_HOME_ID, SAMPLE_PASSWORD, transport)
        peer_crypto = OdelicCrypto(SAMPLE_HOME_ID, SAMPLE_PASSWORD)
        mac = "AA:BB:CC:DD:EE:02"
        nonce = bytes.fromhex("01020304")
        peer_crypto.register_device_nonce(mac, nonce)

        async def _responder(data: bytes, _peer: str | None) -> None:
            if data == b"\x01\x20":
                challenge = peer_crypto.encrypt_login_block(
                    SAMPLE_HOME_ID.to_bytes(4, "little") + nonce + bytes(8)
                )
                await transport.inject_rx(mac, b"\x02\x20" + challenge)
            elif data[:3] == b"\x01\x16\x03":
                dec = peer_crypto.decrypt_login_block(data[3:])
                assert dec[4:8] == SAMPLE_PASSWORD.encode("ascii")
                await transport.inject_rx(mac, b"\x02\x16\x00")
                await transport.inject_rx(mac, b"\x01\x0a\x21\x00\x00\x00")

        transport.set_auto_responder(_responder)
        await mesh.connect(timeout=5.0)
        assert mesh.connected is True
        assert mesh.own_vaddr.hex() == "21000000"

        transport2 = MockTransport(is_peripheral=False)
        mesh2 = OdelicMesh(SAMPLE_HOME_ID, "9999", transport2)

        async def _bad_responder(data: bytes, _peer: str | None) -> None:
            if data == b"\x01\x20":
                challenge = peer_crypto.encrypt_login_block(
                    SAMPLE_HOME_ID.to_bytes(4, "little") + nonce + bytes(8)
                )
                await transport2.inject_rx(mac, b"\x02\x20" + challenge)

        transport2.set_auto_responder(_bad_responder)
        with pytest.raises(AuthenticationError):
            await mesh2.connect(timeout=2.0)

    @pytest.mark.asyncio
    async def test_segment_reassembly(self):
        transport = MockTransport(is_peripheral=True)
        mesh = OdelicMesh(SAMPLE_HOME_ID, SAMPLE_PASSWORD, transport)
        mac = "AA:BB:CC:00:00:02"
        mac_rev = bytes(reversed(bytes.fromhex(mac.replace(":", ""))))
        full_ping = b"\x03\x65\x00\x00\x00\xff" + mac_rev + b"\x25\x00\x00\x00\x28\x00\x01\x0b"
        part1 = bytes([0x04, 0x04, 0x21]) + full_ping[:10]
        part2 = bytes([0x04, 0x04, 0x22]) + full_ping[10:]
        await transport.inject_rx(mac, part1)
        assert len(mesh.lights) == 0
        await transport.inject_rx(mac, part2)
        assert mac in mesh.lights_by_mac
        assert parse_data_event(full_ping).channel == 0xFF

    @pytest.mark.asyncio
    async def test_group_assign_verify_and_identify(self):
        mesh, transport = build_simulated_mesh()
        connect_task = asyncio.create_task(mesh.connect(timeout=5.0))
        await asyncio.sleep(0.02)
        await transport.inject_rx(
            "AA:BB:CC:00:00:01",
            bytes([0x01, 0x00]) + SAMPLE_HOME_ID.to_bytes(4, "little"),
        )
        await connect_task
        await mesh.discover(ping_wait=0.05, info_wait=0.05, fetch_status=True)

        lights = mesh.lights[:3]
        vaddrs = [lt.vaddr for lt in lights]

        results = await mesh.assign_lights_to_group(
            vaddrs, 3, verify=True, verify_timeout=1.0, delay=0.01
        )
        assert results == {va: True for va in vaddrs}
        assert all(lt.group_id == 3 for lt in lights)
        assert 3 in mesh.groups
        assert len(mesh.groups[3].lights) == 3

        target = lights[0]
        target.is_on = True
        before_len = len(transport.sent_packets)
        await target.identify(cycles=2, interval=0.01)
        sent = [pkt for _, pkt in transport.sent_packets[before_len:]]
        assert len(sent) == 4
        assert target.is_on is True

        target.is_on = False
        before_len = len(transport.sent_packets)
        await target.identify(cycles=1, interval=0.01)
        sent = [pkt for _, pkt in transport.sent_packets[before_len:]]
        assert len(sent) == 2
        assert target.is_on is False

        transport.set_auto_responder(None)
        ok = await target.set_group(7, verify=True, verify_timeout=0.05)
        assert ok is False

        await mesh.disconnect()

    @pytest.mark.asyncio
    async def test_bluez_dbus_interfaces_and_marshalling(self):
        if sys.platform != "linux":
            pytest.skip("BlueZ D-Bus transport is Linux-only")

        from dbus_fast import Message, Variant
        from dbus_fast.service import ServiceInterface

        transport = BlueZPeripheralTransport(adapter="hci0")
        received: list[tuple[str, bytes]] = []
        transport.set_rx_handler(lambda mac, data: received.append((mac, data)))

        obj_mgr, _service, write_char, notify_char = transport._build_gatt_interfaces()

        managed = obj_mgr.GetManagedObjects.__wrapped__(obj_mgr)
        assert transport._SERVICE_PATH in managed
        assert transport._CHAR_WRITE_PATH in managed
        assert transport._CHAR_NOTIFY_PATH in managed

        svc_props = managed[transport._SERVICE_PATH]["org.bluez.GattService1"]
        assert svc_props["UUID"].value == PERIPHERAL_UUID.SERVICE
        assert svc_props["Primary"].value is True

        write_props = managed[transport._CHAR_WRITE_PATH]["org.bluez.GattCharacteristic1"]
        assert write_props["UUID"].value == PERIPHERAL_UUID.WRITE_READ
        assert "write-without-response" in write_props["Flags"].value

        notify_props = managed[transport._CHAR_NOTIFY_PATH]["org.bluez.GattCharacteristic1"]
        assert notify_props["UUID"].value == PERIPHERAL_UUID.NOTIFY
        assert "notify" in notify_props["Flags"].value

        msg_mgr = Message(
            destination="org.bluez",
            path=transport._APP_PATH,
            interface="org.freedesktop.DBus.ObjectManager",
            member="GetManagedObjects",
            signature="a{oa{sa{sv}}}",
            body=[managed],
        )
        assert len(msg_mgr._marshall(False)) > 0

        adv_payload = build_phone_advertisement(SAMPLE_HOME_ID, SAMPLE_CLIENT_ID)
        adv_conn = transport._build_advertisement(adv_payload, connectable=True)
        assert adv_conn.Type == "peripheral"
        assert adv_conn.Discoverable is True
        msg_adv = Message(
            destination="org.bluez",
            path=transport._ADV_PATH,
            interface="org.bluez.LEAdvertisement1",
            member="ManufacturerData",
            signature="a{qv}",
            body=[adv_conn.ManufacturerData],
        )
        assert len(msg_adv._marshall(False)) > 0

        adv_bcast = transport._build_advertisement(adv_payload, connectable=False)
        assert adv_bcast.Type == "broadcast"
        assert adv_bcast.Discoverable is False

        req_payload = bytes([0x01, 0x00]) + SAMPLE_HOME_ID.to_bytes(4, "little")
        await write_char.WriteValue.__wrapped__(
            write_char,
            req_payload,
            {"device": Variant("o", "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_01")},
        )
        assert received == [("AA:BB:CC:DD:EE:01", req_payload)]

        signals: list[tuple] = []

        class _FakeBus:
            def _interface_signal_notify(self, *args: object) -> None:
                signals.append(args)

        resp_bytes = build_password_response(SAMPLE_HOME_ID, SAMPLE_PASSWORD)
        ServiceInterface._add_bus(notify_char, _FakeBus(), lambda *_a: None)
        notify_char.notify(resp_bytes)
        assert len(signals) == 1
        _iface, prop_iface, member, sig, body = signals[0]
        assert prop_iface == "org.freedesktop.DBus.Properties"
        assert member == "PropertiesChanged"
        assert sig == "sa{sv}as"
        assert body[0] == "org.bluez.GattCharacteristic1"
        assert body[1]["Value"].value == resp_bytes
        assert transport.supports_targeted_notify is False

    @pytest.mark.asyncio
    async def test_shared_notify_transport_does_not_broadcast_set_link_to_backup(self):
        transport = MockTransport(is_peripheral=True)
        transport.supports_targeted_notify = False
        mesh = OdelicMesh(SAMPLE_HOME_ID, SAMPLE_PASSWORD, transport)

        primary = "AA:BB:CC:00:00:01"
        backup = "AA:BB:CC:00:00:02"
        expected_resp = build_password_response(SAMPLE_HOME_ID, SAMPLE_PASSWORD)

        async def _responder(data: bytes, _peer: str | None) -> None:
            if data == expected_resp:
                await transport.inject_rx(primary, b"\x01\x01")
                await transport.inject_rx(primary, b"\x01\x0a\x65\x00\x00\x00")

        transport.set_auto_responder(_responder)
        connect_task = asyncio.create_task(mesh.connect(timeout=5.0))
        await asyncio.sleep(0.02)
        await transport.inject_rx(
            primary, bytes([0x01, 0x00]) + SAMPLE_HOME_ID.to_bytes(4, "little")
        )
        await connect_task
        assert mesh.connected is True
        assert transport.advertising is False

        sent_before = len(transport.sent_packets)
        await transport.inject_rx(
            backup, bytes([0x01, 0x00]) + SAMPLE_HOME_ID.to_bytes(4, "little")
        )
        await transport.inject_rx(backup, b"\x01\x01")
        assert len(transport.sent_packets) == sent_before
        assert not any(pkt == b"\x01\x10" for _, pkt in transport.sent_packets)
        await mesh.disconnect()

    @pytest.mark.asyncio
    async def test_encrypted_missing_nonce_raises_mesh_connection_error_and_clears_state(self):
        transport = MockTransport(is_peripheral=True)
        mesh = OdelicMesh(SAMPLE_HOME_ID, SAMPLE_PASSWORD, transport)
        mac = "AA:BB:CC:DD:EE:09"

        mesh.connected = True
        mesh.bridge_mac = mac
        mesh.device_type = DEVICE_TYPE_ENCRYPTED
        mesh._peer_types[mac] = DEVICE_TYPE_ENCRYPTED

        with pytest.raises(MeshConnectionError, match="Missing session nonce"):
            await mesh.ping_all(wait_seconds=0.0)
        assert mesh.connected is False

        await mesh._on_connection(mac, False)
        assert mac not in mesh._peer_types

    @pytest.mark.asyncio
    async def test_connect_resets_own_vaddr_and_stops_prior_transport(self):
        transport = MockTransport(is_peripheral=True)
        stop_calls = 0
        orig_stop = transport.stop

        async def _counting_stop() -> None:
            nonlocal stop_calls
            stop_calls += 1
            await orig_stop()

        transport.stop = _counting_stop  # type: ignore[method-assign]
        mesh = OdelicMesh(SAMPLE_HOME_ID, SAMPLE_PASSWORD, transport)
        mac = "AA:BB:CC:00:00:01"
        next_vaddr = bytes.fromhex("65000000")
        expected_resp = build_password_response(SAMPLE_HOME_ID, SAMPLE_PASSWORD)

        async def _responder(data: bytes, _peer: str | None) -> None:
            if data == expected_resp:
                await transport.inject_rx(mac, b"\x01\x01")
                await asyncio.sleep(0.02)
                await transport.inject_rx(mac, b"\x01\x0a" + next_vaddr)

        transport.set_auto_responder(_responder)

        t1 = asyncio.create_task(mesh.connect(timeout=2.0))
        await asyncio.sleep(0.01)
        await transport.inject_rx(mac, bytes([0x01, 0x00]) + SAMPLE_HOME_ID.to_bytes(4, "little"))
        await t1
        assert mesh.own_vaddr == bytes.fromhex("65000000")
        assert stop_calls == 1

        await transport.inject_connection(mac, False)
        assert mesh.connected is False

        next_vaddr = bytes.fromhex("77000000")
        t2 = asyncio.create_task(mesh.connect(timeout=2.0))
        await asyncio.sleep(0.01)
        await transport.inject_rx(mac, bytes([0x01, 0x00]) + SAMPLE_HOME_ID.to_bytes(4, "little"))
        await t2
        assert mesh.own_vaddr == bytes.fromhex("77000000")
        assert stop_calls == 2

        await mesh.disconnect()

    @pytest.mark.asyncio
    async def test_bluez_reuses_gatt_application_across_reconnects_and_timeouts(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        if sys.platform != "linux":
            pytest.skip("BlueZ D-Bus transport is Linux-only")

        from dbus_fast import MessageType, Variant

        created_buses: list[Any] = []
        bluez_owner = ":1.42"

        class _FakeReply:
            def __init__(self, body: list[Any]) -> None:
                self.message_type = MessageType.METHOD_RETURN
                self.body = body

        class _FakeInterface:
            def __init__(self) -> None:
                self.registered: list[str] = []
                self.unregistered: list[str] = []

            async def call_register_application(self, path: str, _opts: dict) -> None:
                self.registered.append(path)

            async def call_unregister_application(self, path: str) -> None:
                self.unregistered.append(path)

            async def call_register_advertisement(self, path: str, _opts: dict) -> None:
                self.registered.append(path)

            async def call_unregister_advertisement(self, path: str) -> None:
                self.unregistered.append(path)

        class _FakeProxy:
            def __init__(self, gatt: _FakeInterface, adv: _FakeInterface) -> None:
                self._gatt = gatt
                self._adv = adv

            def get_interface(self, name: str) -> _FakeInterface:
                return self._gatt if "Gatt" in name else self._adv

        class _FakeBus:
            def __init__(self, *args: object, **kwargs: object) -> None:
                self.connected = True
                self.disconnected = False
                self.exported: dict[str, Any] = {}
                self.gatt = _FakeInterface()
                self.adv = _FakeInterface()
                created_buses.append(self)

            async def connect(self) -> "_FakeBus":
                return self

            async def call(self, msg: Any) -> _FakeReply:
                assert msg.member == "GetNameOwner"
                return _FakeReply([bluez_owner])

            async def introspect(self, _dest: str, _path: str) -> object:
                return object()

            def get_proxy_object(self, _dest: str, _path: str, _intro: object) -> _FakeProxy:
                return _FakeProxy(self.gatt, self.adv)

            def export(self, path: str, iface: Any) -> None:
                self.exported[path] = iface

            def unexport(self, path: str, _iface: Any) -> None:
                self.exported.pop(path, None)

            def disconnect(self) -> None:
                self.connected = False
                self.disconnected = True

        monkeypatch.setattr("dbus_fast.aio.MessageBus", _FakeBus)

        transport = BlueZPeripheralTransport(adapter="hci0")
        mesh = OdelicMesh(SAMPLE_HOME_ID, SAMPLE_PASSWORD, transport)

        for _ in range(5):
            with pytest.raises(MeshConnectionError, match="Timed out"):
                await mesh.connect(timeout=0.01)

        await mesh.disconnect(close_transport=False)

        assert len(created_buses) == 1
        bus = created_buses[0]
        assert bus.disconnected is False
        assert bus.gatt.registered == [transport._APP_PATH]
        assert bus.gatt.unregistered == []
        assert len(bus.adv.registered) == 5
        assert len(bus.adv.unregistered) == 5
        assert transport._ADV_PATH not in bus.exported

        write_char = bus.exported[transport._CHAR_WRITE_PATH]
        notify_char = bus.exported[transport._CHAR_NOTIFY_PATH]
        sent_values: list[bytes] = []
        orig_notify = notify_char.notify
        notify_char.notify = lambda data: (sent_values.append(data), orig_notify(data))
        await write_char.WriteValue.__wrapped__(
            write_char,
            b"\x01\x01",
            {"device": Variant("o", "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_01")},
        )
        assert mesh.connected is False
        assert sent_values == [EXIT_CMD]

        await mesh.disconnect()
        assert bus.gatt.unregistered == [transport._APP_PATH]
        assert bus.disconnected is True
        assert bus.exported == {}

    @pytest.mark.asyncio
    async def test_bluez_rebuilds_on_daemon_restart_and_ignores_stale_session_callbacks(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        if sys.platform != "linux":
            pytest.skip("BlueZ D-Bus transport is Linux-only")

        from dbus_fast import MessageType, Variant
        from dbus_fast.aio import MessageBus

        created_buses: list[Any] = []
        current_bluez_owner = ":1.42"

        class _FakeReply:
            def __init__(self, body: list[Any]) -> None:
                self.message_type = MessageType.METHOD_RETURN
                self.body = body

        class _FakeInterface:
            def __init__(self) -> None:
                self.registered: list[str] = []
                self.unregistered: list[str] = []

            async def call_register_application(self, path: str, _opts: dict) -> None:
                self.registered.append(path)

            async def call_unregister_application(self, path: str) -> None:
                self.unregistered.append(path)

            async def call_register_advertisement(self, path: str, _opts: dict) -> None:
                self.registered.append(path)

            async def call_unregister_advertisement(self, path: str) -> None:
                self.unregistered.append(path)

        class _FakeProxy:
            def __init__(self, gatt: _FakeInterface, adv: _FakeInterface) -> None:
                self._gatt = gatt
                self._adv = adv

            def get_interface(self, name: str) -> _FakeInterface:
                return self._gatt if "Gatt" in name else self._adv

        class _FakeBus:
            def __init__(self, *args: object, **kwargs: object) -> None:
                self.connected = True
                self.disconnected = False
                self.exported: dict[str, Any] = {}
                self.gatt = _FakeInterface()
                self.adv = _FakeInterface()
                created_buses.append(self)

            async def connect(self) -> "_FakeBus":
                return self

            async def call(self, msg: Any) -> _FakeReply:
                assert msg.member == "GetNameOwner"
                return _FakeReply([current_bluez_owner])

            async def introspect(self, _dest: str, _path: str) -> object:
                return object()

            def get_proxy_object(self, _dest: str, _path: str, _intro: object) -> _FakeProxy:
                return _FakeProxy(self.gatt, self.adv)

            def export(self, path: str, iface: Any) -> None:
                self.exported[path] = iface

            def unexport(self, path: str, _iface: Any) -> None:
                self.exported.pop(path, None)

            def disconnect(self) -> None:
                self.connected = False
                self.disconnected = True

        monkeypatch.setattr("dbus_fast.aio.MessageBus", _FakeBus)
        assert MessageBus is not None

        transport = BlueZPeripheralTransport(adapter="hci0")
        rx_events: list[tuple[str, bytes]] = []
        conn_events: list[tuple[str, bool]] = []
        transport.set_rx_handler(lambda mac, data: rx_events.append((mac, data)))
        transport.set_connection_handler(lambda mac, ok: conn_events.append((mac, ok)))

        adv_data = build_phone_advertisement(SAMPLE_HOME_ID, SAMPLE_CLIENT_ID)
        await transport.start(adv_manufacturer_data=adv_data)
        assert len(created_buses) == 1
        bus1 = created_buses[0]
        write1 = bus1.exported[transport._CHAR_WRITE_PATH]
        notify1 = bus1.exported[transport._CHAR_NOTIFY_PATH]
        notify1.StartNotify.__wrapped__(notify1)

        current_bluez_owner = ":1.99"
        await transport.start(adv_manufacturer_data=adv_data)
        assert len(created_buses) == 2
        bus2 = created_buses[1]
        assert bus1.disconnected is True
        assert bus1.exported == {}
        assert bus1.gatt.unregistered == [transport._APP_PATH]
        assert bus1.adv.unregistered == [transport._ADV_PATH]
        assert bus2.disconnected is False
        assert bus2.gatt.registered == [transport._APP_PATH]

        req_payload = bytes([0x01, 0x00]) + SAMPLE_HOME_ID.to_bytes(4, "little")
        await write1.WriteValue.__wrapped__(
            write1,
            req_payload,
            {"device": Variant("o", "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_01")},
        )
        notify1.StopNotify.__wrapped__(notify1)
        await asyncio.sleep(0.01)
        assert rx_events == []
        assert conn_events == []

        write2 = bus2.exported[transport._CHAR_WRITE_PATH]
        await write2.WriteValue.__wrapped__(
            write2,
            req_payload,
            {"device": Variant("o", "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_01")},
        )
        assert rx_events == [("AA:BB:CC:DD:EE:01", req_payload)]

        bus2.connected = False
        with pytest.raises(MeshConnectionError, match="D-Bus connection lost"):
            await transport.send(b"\x01\x11")

        await transport.stop()
        assert bus2.disconnected is True
        assert bus2.exported == {}
