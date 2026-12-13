"""Light platform for the Odelic BLE Mesh Home Assistant integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_CREATE_GROUPS,
    CONF_CREATE_INDIVIDUAL_LIGHTS,
    DEFAULT_CREATE_GROUPS,
    DEFAULT_CREATE_INDIVIDUAL_LIGHTS,
    DOMAIN,
    EFFECT_NIGHTLIGHT,
    EFFECT_NIGHTLIGHT_HIGH,
    EFFECT_NIGHTLIGHT_MID,
    EFFECT_RGB_LOOP,
    NIGHTLIGHT_EFFECT_LEVELS,
)
from .coordinator import OdelicCoordinator
from .odelic_lib.light import OdelicGroup, OdelicLight
from .odelic_lib.protocol import MAX_KELVIN, MIN_KELVIN


def ha_brightness_to_odelic(ha_brightness: int) -> int:
    """Convert Home Assistant brightness (0..255) to Odelic percentage (0..100)."""
    if ha_brightness <= 0:
        return 0
    return max(1, min(100, round(ha_brightness * 100 / 255)))


def odelic_brightness_to_ha(odelic_pct: int | None) -> int | None:
    """Convert Odelic percentage (0..100) to Home Assistant brightness (0..255)."""
    if odelic_pct is None:
        return None
    return max(0, min(255, round(odelic_pct * 255 / 100)))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Odelic light and group entities from a config entry."""
    coordinator: OdelicCoordinator = hass.data[DOMAIN][entry.entry_id]
    create_groups = bool(entry.options.get(CONF_CREATE_GROUPS, DEFAULT_CREATE_GROUPS))
    create_lights = bool(
        entry.options.get(CONF_CREATE_INDIVIDUAL_LIGHTS, DEFAULT_CREATE_INDIVIDUAL_LIGHTS)
    )

    known_groups: set[int] = set()
    known_lights: set[str] = set()

    @callback
    def _sync_entities() -> None:
        new_entities: list[LightEntity] = []
        if create_groups:
            for gid in coordinator.mesh.groups:
                if gid not in known_groups:
                    known_groups.add(gid)
                    new_entities.append(OdelicGroupLightEntity(coordinator, gid))
        if create_lights:
            for light in coordinator.mesh.lights:
                if light.is_sensor:
                    continue
                if light.mac not in known_lights:
                    known_lights.add(light.mac)
                    new_entities.append(OdelicLightEntity(coordinator, light.mac))
        if new_entities:
            async_add_entities(new_entities)

    _sync_entities()
    entry.async_on_unload(coordinator.register_discovery_callback(_sync_entities))


class OdelicGroupLightEntity(CoordinatorEntity[OdelicCoordinator], LightEntity):
    """Home Assistant LightEntity representing an Odelic mesh group (0..254)."""

    _attr_has_entity_name = True
    _attr_min_color_temp_kelvin = MIN_KELVIN
    _attr_max_color_temp_kelvin = MAX_KELVIN
    _attr_supported_features = LightEntityFeature.EFFECT

    def __init__(self, coordinator: OdelicCoordinator, group_id: int) -> None:
        super().__init__(coordinator)
        self._group_id = group_id
        self._attr_unique_id = f"odelic_{coordinator.home_id}_group_{group_id}"
        self._attr_name = None
        self._active_color_mode: ColorMode = ColorMode.COLOR_TEMP
        self._active_effect: str | None = None
        self._last_rgb: tuple[int, int, int] | None = None

    @property
    def _group(self) -> OdelicGroup | None:
        return self.coordinator.mesh.groups.get(self._group_id)

    @property
    def device_info(self) -> DeviceInfo:
        grp = self._group
        extra: dict[str, Any] = {}
        if self.coordinator.hub_device_id is not None:
            extra["via_device_id"] = self.coordinator.hub_device_id
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.coordinator.home_id}_group_{self._group_id}")},
            name=grp.display_name if grp else f"Odelic Group {self._group_id}",
            manufacturer="Odelic",
            model="BLE Mesh Light Group",
            **extra,
        )

    @property
    def available(self) -> bool:
        return self.coordinator.mesh.connected and self._group is not None

    @property
    def is_on(self) -> bool | None:
        grp = self._group
        return grp.is_on if grp is not None else None

    @property
    def brightness(self) -> int | None:
        grp = self._group
        return odelic_brightness_to_ha(grp.brightness) if grp is not None else None

    @property
    def color_temp_kelvin(self) -> int | None:
        grp = self._group
        if grp is None or grp.color_temp is None:
            return None
        from .odelic_lib.protocol import color_temp_to_kelvin

        return color_temp_to_kelvin(grp.color_temp)

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        return self._last_rgb

    @property
    def supported_color_modes(self) -> set[ColorMode]:
        grp = self._group
        if grp is not None and grp.has_rgb_lights:
            return {ColorMode.COLOR_TEMP, ColorMode.RGB}
        return {ColorMode.COLOR_TEMP}

    @property
    def color_mode(self) -> ColorMode:
        if self._active_color_mode == ColorMode.RGB and ColorMode.RGB in self.supported_color_modes:
            return ColorMode.RGB
        return ColorMode.COLOR_TEMP

    @property
    def effect_list(self) -> list[str]:
        effects = [EFFECT_NIGHTLIGHT, EFFECT_NIGHTLIGHT_MID, EFFECT_NIGHTLIGHT_HIGH]
        if ColorMode.RGB in self.supported_color_modes:
            effects.append(EFFECT_RGB_LOOP)
        return effects

    @property
    def effect(self) -> str | None:
        return self._active_effect

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        grp = self._group
        return {
            "odelic_group_id": self._group_id,
            "member_count": len(grp.lights) if grp else 0,
            "member_macs": [lt.mac for lt in grp.lights] if grp else [],
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        grp = self._group
        if grp is None:
            return

        if ATTR_EFFECT in kwargs:
            effect = str(kwargs[ATTR_EFFECT])
            if effect in NIGHTLIGHT_EFFECT_LEVELS:
                level = NIGHTLIGHT_EFFECT_LEVELS[effect]
                await self.coordinator.async_execute(lambda: grp.set_nightlight(level=level))
                self._active_effect = effect
                self._active_color_mode = ColorMode.COLOR_TEMP
                self.async_write_ha_state()
                return
            if effect == EFFECT_RGB_LOOP and ColorMode.RGB in self.supported_color_modes:
                await self.coordinator.async_execute(lambda: grp.set_rgb_loop(True))
                self._active_effect = EFFECT_RGB_LOOP
                self._active_color_mode = ColorMode.RGB
                self.async_write_ha_state()
                return

        if ATTR_RGB_COLOR in kwargs:
            r, g, b = kwargs[ATTR_RGB_COLOR]
            if self._active_effect == EFFECT_RGB_LOOP:
                await self.coordinator.async_execute(lambda: grp.set_rgb_loop(False))
            await self.coordinator.async_execute(lambda: grp.set_rgb(int(r), int(g), int(b)))
            self._last_rgb = (int(r), int(g), int(b))
            self._active_color_mode = ColorMode.RGB
            self._active_effect = None
            self.async_write_ha_state()
            return

        ha_bright = kwargs.get(ATTR_BRIGHTNESS)
        kelvin = kwargs.get(ATTR_COLOR_TEMP_KELVIN)

        if ha_bright is not None or kelvin is not None:
            target_b = (
                ha_brightness_to_odelic(int(ha_bright))
                if ha_bright is not None
                else (grp.brightness if grp.brightness and grp.brightness > 0 else 100)
            )
            target_k = int(kelvin) if kelvin is not None else None
            await self.coordinator.async_execute(
                lambda: grp.set_state(brightness=target_b, kelvin=target_k)
            )
            self._active_color_mode = ColorMode.COLOR_TEMP
            self._active_effect = None
            self.async_write_ha_state()
            return

        await self.coordinator.async_execute(grp.turn_on)
        self._active_effect = None
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        grp = self._group
        if grp is None:
            return
        if self._active_effect == EFFECT_RGB_LOOP:
            await self.coordinator.async_execute(lambda: grp.set_rgb_loop(False))
        await self.coordinator.async_execute(grp.turn_off)
        self._active_effect = None
        self.async_write_ha_state()


class OdelicLightEntity(CoordinatorEntity[OdelicCoordinator], LightEntity):
    """Home Assistant LightEntity representing a single physical Odelic fixture."""

    _attr_has_entity_name = True
    _attr_min_color_temp_kelvin = MIN_KELVIN
    _attr_max_color_temp_kelvin = MAX_KELVIN
    _attr_supported_features = LightEntityFeature.EFFECT

    def __init__(self, coordinator: OdelicCoordinator, mac: str) -> None:
        super().__init__(coordinator)
        self._mac = mac.upper()
        self._attr_unique_id = f"odelic_{coordinator.home_id}_{self._mac.replace(':', '').lower()}"
        self._attr_name = None
        self._active_color_mode: ColorMode = ColorMode.COLOR_TEMP
        self._active_effect: str | None = None

    @property
    def _light(self) -> OdelicLight | None:
        return self.coordinator.mesh.lights_by_mac.get(self._mac)

    @property
    def device_info(self) -> DeviceInfo:
        lt = self._light
        extra: dict[str, Any] = {}
        if self.coordinator.hub_device_id is not None:
            extra["via_device_id"] = self.coordinator.hub_device_id
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.coordinator.home_id}_{self._mac}")},
            name=lt.display_name if lt else f"Odelic {self._mac[-8:]}",
            manufacturer="Odelic",
            model=lt.product_name if lt else "Odelic BLE Light",
            sw_version=lt.firmware_version if lt else None,
            **extra,
        )

    @property
    def available(self) -> bool:
        return self.coordinator.mesh.connected and self._light is not None

    @property
    def is_on(self) -> bool | None:
        lt = self._light
        return lt.is_on if lt is not None else None

    @property
    def brightness(self) -> int | None:
        lt = self._light
        return odelic_brightness_to_ha(lt.brightness) if lt is not None else None

    @property
    def color_temp_kelvin(self) -> int | None:
        lt = self._light
        return lt.color_temp_kelvin if lt is not None else None

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        lt = self._light
        return lt.rgb if lt is not None else None

    @property
    def supported_color_modes(self) -> set[ColorMode]:
        lt = self._light
        if lt is not None and lt.supports_rgb:
            return {ColorMode.COLOR_TEMP, ColorMode.RGB}
        return {ColorMode.COLOR_TEMP}

    @property
    def color_mode(self) -> ColorMode:
        if self._active_color_mode == ColorMode.RGB and ColorMode.RGB in self.supported_color_modes:
            return ColorMode.RGB
        return ColorMode.COLOR_TEMP

    @property
    def effect_list(self) -> list[str]:
        effects = [EFFECT_NIGHTLIGHT, EFFECT_NIGHTLIGHT_MID, EFFECT_NIGHTLIGHT_HIGH]
        if ColorMode.RGB in self.supported_color_modes:
            effects.append(EFFECT_RGB_LOOP)
        return effects

    @property
    def effect(self) -> str | None:
        return self._active_effect

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        lt = self._light
        if lt is None:
            return {"mac": self._mac}
        return {
            "mac": lt.mac,
            "vaddr": lt.vaddr_hex,
            "product_code": f"0x{lt.product_code:02X}",
            "odelic_group_id": lt.group_id,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        lt = self._light
        if lt is None:
            return

        if ATTR_EFFECT in kwargs:
            effect = str(kwargs[ATTR_EFFECT])
            if effect in NIGHTLIGHT_EFFECT_LEVELS:
                level = NIGHTLIGHT_EFFECT_LEVELS[effect]
                await self.coordinator.async_execute(lambda: lt.set_nightlight(level=level))
                self._active_effect = effect
                self._active_color_mode = ColorMode.COLOR_TEMP
                self.async_write_ha_state()
                return
            if effect == EFFECT_RGB_LOOP and lt.supports_rgb:
                await self.coordinator.async_execute(lambda: lt.set_rgb_loop(True))
                self._active_effect = EFFECT_RGB_LOOP
                self._active_color_mode = ColorMode.RGB
                self.async_write_ha_state()
                return

        if ATTR_RGB_COLOR in kwargs:
            r, g, b = kwargs[ATTR_RGB_COLOR]
            if self._active_effect == EFFECT_RGB_LOOP:
                await self.coordinator.async_execute(lambda: lt.set_rgb_loop(False))
            await self.coordinator.async_execute(lambda: lt.set_rgb(int(r), int(g), int(b)))
            self._active_color_mode = ColorMode.RGB
            self._active_effect = None
            self.async_write_ha_state()
            return

        ha_bright = kwargs.get(ATTR_BRIGHTNESS)
        kelvin = kwargs.get(ATTR_COLOR_TEMP_KELVIN)

        if ha_bright is not None or kelvin is not None:
            target_b = (
                ha_brightness_to_odelic(int(ha_bright))
                if ha_bright is not None
                else (lt.brightness if lt.brightness and lt.brightness > 0 else 100)
            )
            target_k = int(kelvin) if kelvin is not None else None
            await self.coordinator.async_execute(
                lambda: lt.set_state(brightness=target_b, kelvin=target_k)
            )
            self._active_color_mode = ColorMode.COLOR_TEMP
            self._active_effect = None
            self.async_write_ha_state()
            return

        await self.coordinator.async_execute(lt.turn_on)
        self._active_effect = None
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        lt = self._light
        if lt is None:
            return
        if self._active_effect == EFFECT_RGB_LOOP:
            await self.coordinator.async_execute(lambda: lt.set_rgb_loop(False))
        await self.coordinator.async_execute(lt.turn_off)
        self._active_effect = None
        self.async_write_ha_state()
