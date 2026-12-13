"""Tests for the Odelic BLE Mesh Home Assistant custom integration."""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from custom_components.odelic.odelic_lib.exceptions import BLEError, MeshConnectionError
from custom_components.odelic.odelic_lib.light import OdelicLight
from custom_components.odelic.odelic_lib.protocol import (
    CHANNEL,
    CMD_ID,
    MSG_ID,
    PACKET_TYPE,
    parse_data_event,
)
from custom_components.odelic.odelic_lib.transport import MockTransport
from tests.conftest import (
    SAMPLE_CLIENT_ID,
    SAMPLE_HOME_ID,
    SAMPLE_OWN_VADDR,
    SAMPLE_PASSWORD,
    build_simulated_mesh,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPONENT_DIR = REPO_ROOT / "custom_components" / "odelic"


def _install_fake_homeassistant(monkeypatch: pytest.MonkeyPatch) -> None:
    """Install lightweight Home Assistant module stubs for unit testing."""
    ha = types.ModuleType("homeassistant")
    ha_const = types.ModuleType("homeassistant.const")
    ha_core = types.ModuleType("homeassistant.core")
    ha_exc = types.ModuleType("homeassistant.exceptions")
    ha_ce = types.ModuleType("homeassistant.config_entries")
    ha_helpers = types.ModuleType("homeassistant.helpers")
    ha_cv = types.ModuleType("homeassistant.helpers.config_validation")
    ha_dr = types.ModuleType("homeassistant.helpers.device_registry")
    ha_ep = types.ModuleType("homeassistant.helpers.entity_platform")
    ha_uc = types.ModuleType("homeassistant.helpers.update_coordinator")
    ha_comp = types.ModuleType("homeassistant.components")
    ha_light = types.ModuleType("homeassistant.components.light")
    ha_button = types.ModuleType("homeassistant.components.button")
    vol_mod = types.ModuleType("voluptuous")

    class _VolMarker:
        def __init__(self, key: Any, default: Any = None) -> None:
            self.key = key
            self.default = default

    vol_mod.Schema = lambda d: d  # type: ignore[attr-defined]
    vol_mod.Required = _VolMarker  # type: ignore[attr-defined]
    vol_mod.Optional = _VolMarker  # type: ignore[attr-defined]
    vol_mod.All = lambda *a: a  # type: ignore[attr-defined]
    vol_mod.Coerce = lambda t: t  # type: ignore[attr-defined]
    vol_mod.Range = lambda **kw: kw  # type: ignore[attr-defined]
    vol_mod.In = lambda v: v  # type: ignore[attr-defined]

    class Platform:
        LIGHT = "light"
        BUTTON = "button"

    class EntityCategory:
        DIAGNOSTIC = "diagnostic"

    ha_const.Platform = Platform  # type: ignore[attr-defined]
    ha_const.EntityCategory = EntityCategory  # type: ignore[attr-defined]
    ha_const.EVENT_HOMEASSISTANT_STOP = "homeassistant_stop"  # type: ignore[attr-defined]

    ha_core.HomeAssistant = object  # type: ignore[attr-defined]
    ha_core.Event = object  # type: ignore[attr-defined]
    ha_core.ServiceCall = object  # type: ignore[attr-defined]
    ha_core.callback = lambda fn: fn  # type: ignore[attr-defined]

    class HomeAssistantError(Exception):
        pass

    class ConfigEntryNotReady(HomeAssistantError):
        pass

    ha_exc.HomeAssistantError = HomeAssistantError  # type: ignore[attr-defined]
    ha_exc.ConfigEntryNotReady = ConfigEntryNotReady  # type: ignore[attr-defined]

    class ConfigEntry:
        def __init__(self, data: dict[str, Any], options: dict[str, Any] | None = None) -> None:
            self.entry_id = "test_entry"
            self.data = data
            self.options = options or {}

    class ConfigFlow:
        def __init_subclass__(cls, **kwargs: Any) -> None:
            super().__init_subclass__()

    class OptionsFlow:
        config_entry: ConfigEntry

    ha_ce.ConfigEntry = ConfigEntry  # type: ignore[attr-defined]
    ha_ce.ConfigFlow = ConfigFlow  # type: ignore[attr-defined]
    ha_ce.ConfigFlowResult = dict  # type: ignore[attr-defined]
    ha_ce.OptionsFlow = OptionsFlow  # type: ignore[attr-defined]

    ha_cv.config_entry_only_config_schema = lambda domain: {"domain": domain}  # type: ignore[attr-defined]

    class DeviceInfo(dict):
        pass

    ha_dr.DeviceInfo = DeviceInfo  # type: ignore[attr-defined]
    ha_dr.async_get = lambda hass: None  # type: ignore[attr-defined]

    ha_ep.AddEntitiesCallback = Any  # type: ignore[attr-defined]

    class UpdateFailed(Exception):
        pass

    class DataUpdateCoordinator:
        def __class_getitem__(cls, _item: Any) -> type:
            return cls

        def __init__(
            self,
            hass: Any,
            logger: Any,
            *,
            name: str,
            update_interval: Any,
            config_entry: Any = None,
        ) -> None:
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.config_entry = config_entry
            self.data = None

        def async_set_updated_data(self, data: Any) -> None:
            self.data = data

        async def async_shutdown(self) -> None:
            pass

    class CoordinatorEntity:
        def __class_getitem__(cls, _item: Any) -> type:
            return cls

        def __init__(self, coordinator: Any) -> None:
            self.coordinator = coordinator

        def async_write_ha_state(self) -> None:
            pass

    ha_uc.DataUpdateCoordinator = DataUpdateCoordinator  # type: ignore[attr-defined]
    ha_uc.CoordinatorEntity = CoordinatorEntity  # type: ignore[attr-defined]
    ha_uc.UpdateFailed = UpdateFailed  # type: ignore[attr-defined]

    class ColorMode:
        COLOR_TEMP = "color_temp"
        RGB = "rgb"

    class LightEntityFeature:
        EFFECT = 4

    class LightEntity:
        pass

    ha_light.ATTR_BRIGHTNESS = "brightness"  # type: ignore[attr-defined]
    ha_light.ATTR_COLOR_TEMP_KELVIN = "color_temp_kelvin"  # type: ignore[attr-defined]
    ha_light.ATTR_EFFECT = "effect"  # type: ignore[attr-defined]
    ha_light.ATTR_RGB_COLOR = "rgb_color"  # type: ignore[attr-defined]
    ha_light.ColorMode = ColorMode  # type: ignore[attr-defined]
    ha_light.LightEntity = LightEntity  # type: ignore[attr-defined]
    ha_light.LightEntityFeature = LightEntityFeature  # type: ignore[attr-defined]

    class ButtonDeviceClass:
        IDENTIFY = "identify"

    class ButtonEntity:
        pass

    ha_button.ButtonDeviceClass = ButtonDeviceClass  # type: ignore[attr-defined]
    ha_button.ButtonEntity = ButtonEntity  # type: ignore[attr-defined]

    ha.const = ha_const  # type: ignore[attr-defined]
    ha.core = ha_core  # type: ignore[attr-defined]
    ha.exceptions = ha_exc  # type: ignore[attr-defined]
    ha.config_entries = ha_ce  # type: ignore[attr-defined]
    ha.helpers = ha_helpers  # type: ignore[attr-defined]
    ha.components = ha_comp  # type: ignore[attr-defined]
    ha_helpers.config_validation = ha_cv  # type: ignore[attr-defined]
    ha_helpers.device_registry = ha_dr  # type: ignore[attr-defined]
    ha_helpers.entity_platform = ha_ep  # type: ignore[attr-defined]
    ha_helpers.update_coordinator = ha_uc  # type: ignore[attr-defined]
    ha_comp.light = ha_light  # type: ignore[attr-defined]
    ha_comp.button = ha_button  # type: ignore[attr-defined]

    for mod_name, mod in {
        "voluptuous": vol_mod,
        "homeassistant": ha,
        "homeassistant.const": ha_const,
        "homeassistant.core": ha_core,
        "homeassistant.exceptions": ha_exc,
        "homeassistant.config_entries": ha_ce,
        "homeassistant.helpers": ha_helpers,
        "homeassistant.helpers.config_validation": ha_cv,
        "homeassistant.helpers.device_registry": ha_dr,
        "homeassistant.helpers.entity_platform": ha_ep,
        "homeassistant.helpers.update_coordinator": ha_uc,
        "homeassistant.components": ha_comp,
        "homeassistant.components.light": ha_light,
        "homeassistant.components.button": ha_button,
    }.items():
        monkeypatch.setitem(sys.modules, mod_name, mod)


class TestHomeAssistantIntegrationPackaging:
    def test_manifest_hacs_brand_and_translations_valid(self):
        manifest = json.loads((COMPONENT_DIR / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["domain"] == "odelic"
        assert manifest["config_flow"] is True
        assert manifest["version"]
        assert manifest["categories"] == ["lighting.lighting_systems"]
        assert any(req.startswith("pycryptodome") for req in manifest["requirements"])
        assert any(req.startswith("dbus-fast") for req in manifest["requirements"])

        # Hassfest key order: domain, name, then alphabetical
        keys = list(manifest.keys())
        assert keys[:2] == ["domain", "name"]
        assert keys[2:] == sorted(keys[2:])

        hacs = json.loads((REPO_ROOT / "hacs.json").read_text(encoding="utf-8"))
        assert hacs["name"] == "Odelic BLE Mesh"

        strings = json.loads((COMPONENT_DIR / "strings.json").read_text(encoding="utf-8"))
        en = json.loads((COMPONENT_DIR / "translations" / "en.json").read_text(encoding="utf-8"))
        ja = json.loads((COMPONENT_DIR / "translations" / "ja.json").read_text(encoding="utf-8"))
        assert strings == en
        assert set(ja.keys()) == set(strings.keys())
        assert "user" in strings["config"]["step"]
        assert (COMPONENT_DIR / "services.yaml").exists()
        assert (COMPONENT_DIR / "brand" / "icon.png").exists()


class TestHomeAssistantEntitiesAndFlow:
    def test_config_flow_validation(self, monkeypatch: pytest.MonkeyPatch):
        _install_fake_homeassistant(monkeypatch)
        cf = importlib.import_module("custom_components.odelic.config_flow")

        assert (
            cf.validate_user_input({"home_id": SAMPLE_HOME_ID, "password": SAMPLE_PASSWORD}) == {}
        )
        assert "password" in cf.validate_user_input({"home_id": SAMPLE_HOME_ID, "password": "42"})
        assert "home_id" in cf.validate_user_input({"home_id": -1, "password": SAMPLE_PASSWORD})
        assert "central_address" in cf.validate_user_input(
            {
                "home_id": SAMPLE_HOME_ID,
                "password": SAMPLE_PASSWORD,
                "transport": "central",
                "central_address": "",
            }
        )

    @pytest.mark.asyncio
    async def test_group_and_light_entities_kelvin_workflow(self, monkeypatch: pytest.MonkeyPatch):
        _install_fake_homeassistant(monkeypatch)
        coord_mod = importlib.import_module("custom_components.odelic.coordinator")
        light_mod = importlib.import_module("custom_components.odelic.light")
        button_mod = importlib.import_module("custom_components.odelic.button")

        from homeassistant.config_entries import ConfigEntry

        _demo_mesh, transport = build_simulated_mesh()

        class _FakeHass:
            def async_create_task(self, coro: Any, name: str | None = None) -> asyncio.Task[Any]:
                return asyncio.create_task(coro)

        entry = ConfigEntry(
            data={
                "home_id": SAMPLE_HOME_ID,
                "password": SAMPLE_PASSWORD,
                "adapter": "hci0",
                "transport": "bluez",
                "client_id": SAMPLE_CLIENT_ID.hex(),
            },
            options={"poll_interval": 30},
        )
        coordinator = coord_mod.OdelicCoordinator(_FakeHass(), entry, transport=transport)

        start_task = asyncio.create_task(
            coordinator.async_connect_and_discover(timeout=5.0, ping_wait=0.05, info_wait=0.05)
        )
        await asyncio.sleep(0.02)
        await transport.inject_rx(
            "AA:BB:CC:00:00:01",
            bytes([0x01, 0x00]) + SAMPLE_HOME_ID.to_bytes(4, "little"),
        )
        await start_task

        assert coordinator.mesh.connected is True
        assert len(coordinator.mesh.lights) == 4
        assert set(coordinator.mesh.groups.keys()) == {1, 2}

        grp1 = light_mod.OdelicGroupLightEntity(coordinator, 1)
        assert grp1.available is True
        assert grp1.is_on is True
        initial_ha_brightness = grp1.brightness
        assert initial_ha_brightness == light_mod.odelic_brightness_to_ha(75)
        assert "rgb" in grp1.supported_color_modes

        await grp1.async_turn_on(color_temp_kelvin=2700)
        assert grp1.color_temp_kelvin == 2700
        assert grp1.brightness == initial_ha_brightness
        assert any(
            len(pkt) == 20 and pkt[10] == 0xC1 and pkt[11] == 0 and pkt[19] == 1
            for _, pkt in transport.sent_packets
        )

        await grp1.async_turn_on(color_temp_kelvin=3840)
        assert grp1.color_temp_kelvin == 3840
        assert any(
            len(pkt) == 20 and pkt[10] == 0xC1 and pkt[11] == 6 and pkt[19] == 1
            for _, pkt in transport.sent_packets
        )

        await grp1.async_turn_on(effect="Nightlight")
        assert grp1.effect == "Nightlight"
        await grp1.async_turn_on(rgb_color=(255, 0, 0))
        assert grp1.color_mode == "rgb"
        assert grp1.rgb_color == (255, 0, 0)

        await grp1.async_turn_off()
        assert grp1.is_on is False

        cct_mac = "AA:BB:CC:00:00:01"
        lt_ent = light_mod.OdelicLightEntity(coordinator, cct_mac)
        assert lt_ent.supported_color_modes == {"color_temp"}
        await lt_ent.async_turn_on(brightness=128, color_temp_kelvin=2700)
        assert lt_ent.is_on is True
        assert lt_ent.color_temp_kelvin == 2700

        id_btn = button_mod.OdelicIdentifyLightButton(coordinator, cct_mac)
        assert id_btn.available is True

        await coordinator.async_shutdown()

    @pytest.mark.asyncio
    async def test_overnight_wall_power_cut_and_staggered_morning_power_on(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """Simulate cutting wall power overnight, then restoring two groups at different times."""
        _install_fake_homeassistant(monkeypatch)
        coord_mod = importlib.import_module("custom_components.odelic.coordinator")
        light_mod = importlib.import_module("custom_components.odelic.light")

        from homeassistant.config_entries import ConfigEntry

        transport = MockTransport(is_peripheral=True)

        fixtures = {
            "g1": {
                "mac": "AA:BB:CC:00:00:01",
                "vaddr": bytes.fromhex("01000000"),
                "prod": 0x10,
                "group": 1,
                "powered": True,
            },
            "g2": {
                "mac": "AA:BB:CC:00:00:02",
                "vaddr": bytes.fromhex("02000000"),
                "prod": 0x28,
                "group": 2,
                "powered": True,
            },
        }

        async def _responder(data: bytes, _peer: str | None) -> None:
            powered = [f for f in fixtures.values() if f["powered"]]
            if not powered:
                return
            bridge = str(powered[0]["mac"])
            if (
                len(data) >= 2
                and data[0] == PACKET_TYPE.RESPONSE
                and data[1] == CMD_ID.GET_PASSWORD
            ):
                await transport.inject_rx(bridge, bytes([PACKET_TYPE.CMD, CMD_ID.WELCOME]))
                await transport.inject_rx(
                    bridge, bytes([PACKET_TYPE.CMD, CMD_ID.GET_VIRTUAL_ADDR]) + SAMPLE_OWN_VADDR
                )
                root_rev = bytes(reversed(bytes.fromhex(bridge.replace(":", ""))))
                await transport.inject_rx(
                    bridge,
                    bytes([PACKET_TYPE.CMD, CMD_ID.BROADCAST_MESHINFO])
                    + root_rev
                    + len(powered).to_bytes(2, "little"),
                )
                return
            if len(data) >= 6 and data[0] == PACKET_TYPE.DATA_EVENT:
                pkt = parse_data_event(data)
                if pkt.channel == CHANNEL.PING_REQUEST:
                    for f in powered:
                        mac_rev = bytes(reversed(bytes.fromhex(str(f["mac"]).replace(":", ""))))
                        await transport.inject_rx(
                            bridge,
                            b"\x03"
                            + SAMPLE_OWN_VADDR
                            + bytes([CHANNEL.PING_RESPONSE])
                            + mac_rev
                            + bytes(f["vaddr"])
                            + (20307).to_bytes(2, "little")
                            + bytes([4, 11]),
                        )
                    return
                if len(pkt.payload) < 5:
                    return
                mid = pkt.payload[4]
                if mid == MSG_ID.REQUEST_PRODUCT_ID:
                    for f in powered:
                        if pkt.destination in (b"\xff\xff\xff\xff", f["vaddr"]):
                            mac_rev = bytes(reversed(bytes.fromhex(str(f["mac"]).replace(":", ""))))
                            await transport.inject_rx(
                                bridge,
                                b"\x03"
                                + SAMPLE_OWN_VADDR
                                + bytes([CHANNEL.RESPONSE_MAIN])
                                + bytes(f["vaddr"])
                                + bytes([MSG_ID.PRODUCT_ID_RESPONSE])
                                + mac_rev
                                + bytes([int(f["prod"]), 0, 0]),
                            )
                elif mid == MSG_ID.REQUEST_GROUP_ID:
                    for f in powered:
                        if pkt.destination in (b"\xff\xff\xff\xff", f["vaddr"]):
                            await transport.inject_rx(
                                bridge,
                                b"\x03"
                                + SAMPLE_OWN_VADDR
                                + bytes([CHANNEL.RESPONSE_MAIN])
                                + bytes(f["vaddr"])
                                + bytes(
                                    [
                                        MSG_ID.GROUP_ID_RESPONSE,
                                        0x11,
                                        0,
                                        0,
                                        0,
                                        0,
                                        0,
                                        0,
                                        int(f["group"]),
                                        0,
                                    ]
                                ),
                            )
                elif mid == MSG_ID.REQUEST_STATUS:
                    for f in powered:
                        if pkt.destination in (b"\xff\xff\xff\xff", f["vaddr"]):
                            await transport.inject_rx(
                                bridge,
                                b"\x03"
                                + SAMPLE_OWN_VADDR
                                + bytes([CHANNEL.RESPONSE_MAIN])
                                + bytes(f["vaddr"])
                                + bytes([MSG_ID.STATUS_MAIN, 0, 0, 0, 0, 0, 0]),
                            )

        transport.set_auto_responder(_responder)

        class _FakeHass:
            def async_create_task(self, coro: Any, name: str | None = None) -> asyncio.Task[Any]:
                return asyncio.create_task(coro)

        entry = ConfigEntry(
            data={
                "home_id": SAMPLE_HOME_ID,
                "password": SAMPLE_PASSWORD,
                "adapter": "hci0",
                "transport": "bluez",
                "client_id": SAMPLE_CLIENT_ID.hex(),
            },
            options={"poll_interval": 15},
        )
        coordinator = coord_mod.OdelicCoordinator(_FakeHass(), entry, transport=transport)
        grp1 = light_mod.OdelicGroupLightEntity(coordinator, 1)
        grp2 = light_mod.OdelicGroupLightEntity(coordinator, 2)

        task = asyncio.create_task(
            coordinator.async_connect_and_discover(timeout=5.0, ping_wait=0.05, info_wait=0.05)
        )
        await asyncio.sleep(0.02)
        await transport.inject_rx(
            str(fixtures["g1"]["mac"]),
            bytes([0x01, 0x00]) + SAMPLE_HOME_ID.to_bytes(4, "little"),
        )
        await task
        assert grp1.available is True and grp1.is_on is True
        assert grp2.available is True and grp2.is_on is True

        fixtures["g1"]["powered"] = False
        fixtures["g2"]["powered"] = False
        await coordinator._async_update_data()
        await coordinator._async_update_data()
        assert coordinator.mesh.connected is False
        assert grp1.available is False and grp1.is_on is False
        assert grp2.available is False and grp2.is_on is False

        fixtures["g1"]["powered"] = True
        if coordinator._reconnect_task is not None:
            coordinator._reconnect_task.cancel()
        task2 = asyncio.create_task(
            coordinator.async_connect_and_discover(timeout=5.0, ping_wait=0.05, info_wait=0.05)
        )
        await asyncio.sleep(0.02)
        await transport.inject_rx(
            str(fixtures["g1"]["mac"]),
            bytes([0x01, 0x00]) + SAMPLE_HOME_ID.to_bytes(4, "little"),
        )
        await task2
        assert grp1.available is True and grp1.is_on is True
        assert grp2.available is True and grp2.is_on is False

        fixtures["g2"]["powered"] = True
        fixtures["g2"]["vaddr"] = bytes.fromhex("99000000")
        root_rev = bytes(reversed(bytes.fromhex(str(fixtures["g1"]["mac"]).replace(":", ""))))
        await transport.inject_rx(
            str(fixtures["g1"]["mac"]),
            bytes([PACKET_TYPE.CMD, CMD_ID.BROADCAST_MESHINFO])
            + root_rev
            + (2).to_bytes(2, "little"),
        )
        assert coordinator._rediscover_task is not None
        await coordinator._rediscover_task
        assert grp2.is_on is True
        assert coordinator.mesh.lights_by_mac[str(fixtures["g2"]["mac"])].vaddr == bytes.fromhex(
            "99000000"
        )

        fixtures["g2"]["powered"] = False
        await coordinator._async_update_data()
        assert grp2.is_on is True
        await coordinator._async_update_data()
        assert grp2.is_on is False
        assert grp1.is_on is True

        await coordinator.async_shutdown()

    @pytest.mark.asyncio
    async def test_reconnect_loop_continues_if_disconnected_during_discovery(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        _install_fake_homeassistant(monkeypatch)
        coord_mod = importlib.import_module("custom_components.odelic.coordinator")

        from homeassistant.config_entries import ConfigEntry

        transport = MockTransport(is_peripheral=True)

        class _FakeHass:
            def async_create_task(self, coro: Any, name: str | None = None) -> asyncio.Task[Any]:
                return asyncio.create_task(coro)

        entry = ConfigEntry(
            data={
                "home_id": SAMPLE_HOME_ID,
                "password": SAMPLE_PASSWORD,
                "adapter": "hci0",
                "transport": "bluez",
            }
        )
        coordinator = coord_mod.OdelicCoordinator(_FakeHass(), entry, transport=transport)

        calls = 0

        async def _flaky_connect_and_discover(*, timeout: float = 25.0, **_kw: Any) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                coordinator.mesh.connected = False
            else:
                coordinator.mesh.connected = True
                coordinator.mesh.bridge_mac = "AA:BB:CC:00:00:01"

        coordinator.async_connect_and_discover = _flaky_connect_and_discover  # type: ignore[method-assign]
        orig_sleep = asyncio.sleep
        monkeypatch.setattr(coord_mod.asyncio, "sleep", lambda _s: orig_sleep(0))

        await coordinator._reconnect_loop()
        assert calls == 2
        assert coordinator.mesh.connected is True

        await coordinator.async_shutdown()

    @pytest.mark.asyncio
    async def test_silent_poll_reset_uses_reset_session_not_full_stop(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        _install_fake_homeassistant(monkeypatch)
        coord_mod = importlib.import_module("custom_components.odelic.coordinator")

        from homeassistant.config_entries import ConfigEntry

        class _TrackingTransport(MockTransport):
            def __init__(self) -> None:
                super().__init__(is_peripheral=True)
                self.stop_calls = 0
                self.reset_calls = 0

            async def stop(self) -> None:
                self.stop_calls += 1
                await super().stop()

            async def reset_session(self) -> None:
                self.reset_calls += 1
                await self.stop_advertising()

        transport = _TrackingTransport()

        class _FakeHass:
            def async_create_task(self, coro: Any, name: str | None = None) -> asyncio.Task[Any]:
                return asyncio.create_task(coro)

        entry = ConfigEntry(
            data={
                "home_id": SAMPLE_HOME_ID,
                "password": SAMPLE_PASSWORD,
                "adapter": "hci0",
                "transport": "bluez",
            }
        )
        coordinator = coord_mod.OdelicCoordinator(_FakeHass(), entry, transport=transport)
        coordinator.mesh.connected = True
        coordinator.mesh.bridge_mac = "AA:BB:CC:00:00:01"

        await coordinator._async_update_data()
        await coordinator._async_update_data()
        assert coordinator.mesh.connected is False
        assert transport.reset_calls >= 1
        assert transport.stop_calls == 0

        await coordinator.async_shutdown()
        assert transport.stop_calls == 1

    @pytest.mark.asyncio
    async def test_late_status_reply_clears_missed_poll_counter_and_prevents_flapping(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        _install_fake_homeassistant(monkeypatch)
        coord_mod = importlib.import_module("custom_components.odelic.coordinator")
        light_mod = importlib.import_module("custom_components.odelic.light")

        from homeassistant.config_entries import ConfigEntry

        transport = MockTransport(is_peripheral=True)

        class _FakeHass:
            def async_create_task(self, coro: Any, name: str | None = None) -> asyncio.Task[Any]:
                return asyncio.create_task(coro)

        entry = ConfigEntry(
            data={
                "home_id": SAMPLE_HOME_ID,
                "password": SAMPLE_PASSWORD,
                "adapter": "hci0",
                "transport": "bluez",
            }
        )
        coordinator = coord_mod.OdelicCoordinator(_FakeHass(), entry, transport=transport)
        monkeypatch.setattr(coord_mod, "_STATUS_POLL_WAIT_SECONDS", 0.02)

        coordinator.mesh.connected = True
        coordinator.mesh.bridge_mac = "AA:BB:CC:00:00:01"
        coordinator.mesh.own_vaddr = SAMPLE_OWN_VADDR

        fast_light = OdelicLight(
            mac="AA:BB:CC:00:00:02",
            vaddr=bytes.fromhex("02000000"),
            mesh=coordinator.mesh,
            group_id=2,
            is_on=True,
        )
        slow_light = OdelicLight(
            mac="AA:BB:CC:00:00:01",
            vaddr=bytes.fromhex("01000000"),
            mesh=coordinator.mesh,
            group_id=1,
            is_on=True,
        )
        for lt in (fast_light, slow_light):
            coordinator.mesh.lights_by_mac[lt.mac] = lt
            coordinator.mesh.lights_by_vaddr[lt.vaddr] = lt

        async def _responder(_data: bytes, _peer: str | None) -> None:
            await transport.inject_rx(
                fast_light.mac,
                b"\x03"
                + SAMPLE_OWN_VADDR
                + bytes([CHANNEL.RESPONSE_MAIN])
                + fast_light.vaddr
                + bytes([MSG_ID.STATUS_MAIN, 0, 0, 0, 0, 0, 0]),
            )

            async def _late() -> None:
                await asyncio.sleep(0.04)
                await transport.inject_rx(
                    slow_light.mac,
                    b"\x03"
                    + SAMPLE_OWN_VADDR
                    + bytes([CHANNEL.RESPONSE_MAIN])
                    + slow_light.vaddr
                    + bytes([MSG_ID.STATUS_MAIN, 0, 0, 0, 0, 0, 0]),
                )

            asyncio.create_task(_late())

        transport.set_auto_responder(_responder)
        grp1 = light_mod.OdelicGroupLightEntity(coordinator, 1)

        for _ in range(4):
            await coordinator._async_update_data()
            assert slow_light.is_on is True
            assert grp1.is_on is True
            await asyncio.sleep(0.06)
            assert coordinator._missed_status_polls.get(slow_light.mac, 0) == 0

        await coordinator.async_shutdown()

    @pytest.mark.asyncio
    async def test_setup_entry_waits_in_background_on_timeout_and_sets_via_device_id(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        _install_fake_homeassistant(monkeypatch)
        init_mod = importlib.import_module("custom_components.odelic")
        coord_mod = importlib.import_module("custom_components.odelic.coordinator")
        light_mod = importlib.import_module("custom_components.odelic.light")
        button_mod = importlib.import_module("custom_components.odelic.button")

        from homeassistant.config_entries import ConfigEntry

        class _FakeHubDevice:
            id = "hub_reg_id_1234"

        class _FakeDevReg:
            def async_get_or_create(self, **_kw: Any) -> _FakeHubDevice:
                return _FakeHubDevice()

        monkeypatch.setattr(init_mod.dr, "async_get", lambda _hass: _FakeDevReg())

        class _FakeConfigEntries:
            def __init__(self) -> None:
                self.forwarded: list[Any] = []

            async def async_forward_entry_setups(self, entry: Any, platforms: Any) -> None:
                self.forwarded.append((entry.entry_id, list(platforms)))

        class _FakeBus:
            def async_listen_once(self, _event: str, _cb: Any) -> Any:
                return lambda: None

        class _FakeServices:
            def __init__(self) -> None:
                self.registered: set[tuple[str, str]] = set()

            def has_service(self, domain: str, srv: str) -> bool:
                return (domain, srv) in self.registered

            def async_register(self, domain: str, srv: str, _fn: Any, **_kw: Any) -> None:
                self.registered.add((domain, srv))

        class _FakeHass:
            def __init__(self) -> None:
                self.data: dict[str, Any] = {}
                self.config_entries = _FakeConfigEntries()
                self.bus = _FakeBus()
                self.services = _FakeServices()

            def async_create_task(self, coro: Any, name: str | None = None) -> asyncio.Task[Any]:
                return asyncio.create_task(coro)

        entry = ConfigEntry(
            data={
                "home_id": SAMPLE_HOME_ID,
                "password": SAMPLE_PASSWORD,
                "adapter": "hci0",
                "transport": "bluez",
            }
        )
        entry.async_on_unload = lambda _cb: None  # type: ignore[attr-defined]
        entry.add_update_listener = lambda _cb: lambda: None  # type: ignore[attr-defined]

        reconnect_started = False
        shutdown_called = False

        async def _timeout_start(self: Any) -> None:
            raise MeshConnectionError("No lights powered on")

        async def _track_shutdown(self: Any) -> None:
            nonlocal shutdown_called
            shutdown_called = True

        def _track_reconnect(self: Any) -> None:
            nonlocal reconnect_started
            reconnect_started = True

        monkeypatch.setattr(coord_mod.OdelicCoordinator, "async_start", _timeout_start)
        monkeypatch.setattr(coord_mod.OdelicCoordinator, "async_shutdown", _track_shutdown)
        monkeypatch.setattr(coord_mod.OdelicCoordinator, "async_start_reconnect", _track_reconnect)

        hass = _FakeHass()
        ok = await init_mod.async_setup_entry(hass, entry)
        assert ok is True
        assert reconnect_started is True
        assert shutdown_called is False

        coord = hass.data["odelic"][entry.entry_id]
        assert coord.hub_device_id == "hub_reg_id_1234"
        grp_info = light_mod.OdelicGroupLightEntity(coord, 1).device_info
        assert grp_info["via_device_id"] == "hub_reg_id_1234"
        assert "via_device" not in grp_info
        btn_info = button_mod.OdelicIdentifyGroupButton(coord, 1).device_info
        assert btn_info["via_device_id"] == "hub_reg_id_1234"
        assert "via_device" not in btn_info

        async def _ble_error_start(self: Any) -> None:
            raise BLEError("bluetoothd unavailable")

        monkeypatch.setattr(coord_mod.OdelicCoordinator, "async_start", _ble_error_start)
        hass2 = _FakeHass()
        with pytest.raises(init_mod.ConfigEntryNotReady):
            await init_mod.async_setup_entry(hass2, entry)
        assert shutdown_called is True
