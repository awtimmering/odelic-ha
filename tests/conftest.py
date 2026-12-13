"""Shared test helpers, Home Assistant stubs, and simulated BLE mesh fixtures."""

from __future__ import annotations

import sys
import types
from typing import Any


def install_ha_stubs() -> None:
    """Install lightweight Home Assistant and voluptuous stubs when running outside HA."""
    if "homeassistant" in sys.modules and "voluptuous" in sys.modules:
        return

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
        sys.modules.setdefault(mod_name, mod)


install_ha_stubs()

from custom_components.odelic.odelic_lib.mesh import OdelicMesh  # noqa: E402
from custom_components.odelic.odelic_lib.protocol import (  # noqa: E402
    CHANNEL,
    CMD_ID,
    MSG_ID,
    PACKET_TYPE,
    parse_data_event,
)
from custom_components.odelic.odelic_lib.transport import MockTransport  # noqa: E402

SAMPLE_HOME_ID = 1234
SAMPLE_PASSWORD = "5678"
SAMPLE_CLIENT_ID = bytes.fromhex("112233445566")
SAMPLE_OWN_VADDR = bytes.fromhex("65000000")

# Synthetic simulated fixtures
SIMULATED_LIGHTS: list[dict[str, object]] = [
    {
        "mac": "AA:BB:CC:00:00:01",
        "vaddr": bytes.fromhex("01000000"),
        "product": 0x10,
        "ver": (20307, 4, 11),
        "group": 1,
        "color_idx": 10,
        "dim_idx": 5,
    },
    {
        "mac": "AA:BB:CC:00:00:02",
        "vaddr": bytes.fromhex("02000000"),
        "product": 0x28,
        "ver": (40, 1, 11),
        "group": 1,
        "color_idx": 10,
        "dim_idx": 5,
    },
    {
        "mac": "AA:BB:CC:00:00:03",
        "vaddr": bytes.fromhex("03000000"),
        "product": 0x14,
        "ver": (20307, 4, 11),
        "group": 2,
        "color_idx": 4,
        "dim_idx": 2,
    },
    {
        "mac": "AA:BB:CC:00:00:04",
        "vaddr": bytes.fromhex("04000000"),
        "product": 0x28,
        "ver": (40, 1, 11),
        "group": 2,
        "color_idx": 4,
        "dim_idx": 2,
    },
]


def build_simulated_mesh(
    home_id: int = SAMPLE_HOME_ID,
    password: str = SAMPLE_PASSWORD,
) -> tuple[OdelicMesh, MockTransport]:
    """Create an in-memory simulated Odelic BLE mesh for deterministic testing."""
    transport = MockTransport(is_peripheral=True)
    mesh = OdelicMesh(home_id, password, transport, client_id=SAMPLE_CLIENT_ID)
    bridge_mac = str(SIMULATED_LIGHTS[0]["mac"])
    groups_by_vaddr: dict[bytes, int] = {
        bytes(item["vaddr"]): int(item["group"]) for item in SIMULATED_LIGHTS
    }

    async def _responder(data: bytes, _peer: str | None) -> None:
        if len(data) >= 2 and data[0] == PACKET_TYPE.RESPONSE and data[1] == CMD_ID.GET_PASSWORD:
            await transport.inject_rx(bridge_mac, bytes([PACKET_TYPE.CMD, CMD_ID.WELCOME]))
            await transport.inject_rx(
                bridge_mac, bytes([PACKET_TYPE.CMD, CMD_ID.GET_VIRTUAL_ADDR]) + SAMPLE_OWN_VADDR
            )
            root_rev = bytes(reversed(bytes.fromhex(bridge_mac.replace(":", ""))))
            await transport.inject_rx(
                bridge_mac,
                bytes([PACKET_TYPE.CMD, CMD_ID.BROADCAST_MESHINFO])
                + root_rev
                + len(SIMULATED_LIGHTS).to_bytes(2, "little"),
            )
            return

        if len(data) < 6 or data[0] != PACKET_TYPE.DATA_EVENT:
            return

        pkt = parse_data_event(data)
        if pkt.channel == CHANNEL.PING_REQUEST:
            for item in SIMULATED_LIGHTS:
                mac_rev = bytes(reversed(bytes.fromhex(str(item["mac"]).replace(":", ""))))
                ver_prod, ver_maj, ver_min = item["ver"]  # type: ignore[misc]
                await transport.inject_rx(
                    bridge_mac,
                    b"\x03"
                    + SAMPLE_OWN_VADDR
                    + bytes([CHANNEL.PING_RESPONSE])
                    + mac_rev
                    + bytes(item["vaddr"])
                    + int(ver_prod).to_bytes(2, "little")
                    + bytes([int(ver_maj), int(ver_min)]),
                )
            return

        if len(pkt.payload) < 5:
            return
        mid = pkt.payload[4]

        if mid == MSG_ID.REQUEST_PRODUCT_ID:
            for item in SIMULATED_LIGHTS:
                if pkt.destination in (b"\xff\xff\xff\xff", item["vaddr"]):
                    mac_rev = bytes(reversed(bytes.fromhex(str(item["mac"]).replace(":", ""))))
                    await transport.inject_rx(
                        bridge_mac,
                        b"\x03"
                        + SAMPLE_OWN_VADDR
                        + bytes([CHANNEL.RESPONSE_MAIN])
                        + bytes(item["vaddr"])
                        + bytes([MSG_ID.PRODUCT_ID_RESPONSE])
                        + mac_rev
                        + bytes([int(item["product"]), 0, 0]),
                    )
        elif mid == MSG_ID.ASSIGN_GROUP and len(pkt.payload) >= 12:
            if pkt.destination in groups_by_vaddr:
                groups_by_vaddr[pkt.destination] = pkt.payload[11]
        elif mid == MSG_ID.REQUEST_GROUP_ID:
            for item in SIMULATED_LIGHTS:
                vaddr = bytes(item["vaddr"])
                if pkt.destination in (b"\xff\xff\xff\xff", vaddr):
                    await transport.inject_rx(
                        bridge_mac,
                        b"\x03"
                        + SAMPLE_OWN_VADDR
                        + bytes([CHANNEL.RESPONSE_MAIN])
                        + vaddr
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
                                groups_by_vaddr[vaddr],
                                0,
                            ]
                        ),
                    )
        elif mid == MSG_ID.REQUEST_STATUS:
            for item in SIMULATED_LIGHTS:
                vaddr = bytes(item["vaddr"])
                if pkt.destination in (b"\xff\xff\xff\xff", vaddr):
                    await transport.inject_rx(
                        bridge_mac,
                        b"\x03"
                        + SAMPLE_OWN_VADDR
                        + bytes([CHANNEL.RESPONSE_MAIN])
                        + vaddr
                        + bytes(
                            [
                                MSG_ID.STATUS_MAIN,
                                int(item["color_idx"]),
                                int(item["dim_idx"]),
                                0,
                                0,
                                0,
                                0,
                            ]
                        ),
                    )

    transport.set_auto_responder(_responder)
    return mesh, transport
