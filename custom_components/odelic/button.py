"""Button platform for Odelic BLE Mesh (Identify/Blink & Refresh Mesh)."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_CREATE_GROUPS,
    CONF_CREATE_INDIVIDUAL_LIGHTS,
    DEFAULT_CREATE_GROUPS,
    DEFAULT_CREATE_INDIVIDUAL_LIGHTS,
    DOMAIN,
)
from .coordinator import OdelicCoordinator
from .odelic_lib.exceptions import OdelicError


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Odelic button entities."""
    coordinator: OdelicCoordinator = hass.data[DOMAIN][entry.entry_id]
    create_groups = bool(entry.options.get(CONF_CREATE_GROUPS, DEFAULT_CREATE_GROUPS))
    create_lights = bool(
        entry.options.get(CONF_CREATE_INDIVIDUAL_LIGHTS, DEFAULT_CREATE_INDIVIDUAL_LIGHTS)
    )

    # Always expose a hub-level Refresh / Ping button
    async_add_entities([OdelicRefreshMeshButton(coordinator)])

    known_groups: set[int] = set()
    known_lights: set[str] = set()

    @callback
    def _sync_buttons() -> None:
        new_entities: list[ButtonEntity] = []
        if create_groups:
            for gid in coordinator.mesh.groups:
                if gid not in known_groups:
                    known_groups.add(gid)
                    new_entities.append(OdelicIdentifyGroupButton(coordinator, gid))
        if create_lights:
            for light in coordinator.mesh.lights:
                if light.is_sensor:
                    continue
                if light.mac not in known_lights:
                    known_lights.add(light.mac)
                    new_entities.append(OdelicIdentifyLightButton(coordinator, light.mac))
        if new_entities:
            async_add_entities(new_entities)

    _sync_buttons()
    entry.async_on_unload(coordinator.register_discovery_callback(_sync_buttons))


class OdelicRefreshMeshButton(CoordinatorEntity[OdelicCoordinator], ButtonEntity):
    """Trigger a full Odelic mesh ping, product/group discovery, and status refresh."""

    _attr_has_entity_name = True
    _attr_name = "Refresh Mesh"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:bluetooth-connect"

    def __init__(self, coordinator: OdelicCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"odelic_{coordinator.home_id}_refresh_mesh"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, f"hub_{self.coordinator.home_id}")},
            name=f"Odelic Mesh ({self.coordinator.home_id})",
            manufacturer="Odelic",
            model="BLE Mesh Hub",
        )

    async def async_press(self) -> None:
        try:
            await self.coordinator.async_connect_and_discover()
        except OdelicError as exc:
            raise HomeAssistantError(str(exc)) from exc


class OdelicIdentifyLightButton(CoordinatorEntity[OdelicCoordinator], ButtonEntity):
    """Blink a single Odelic light twice to locate it physically."""

    _attr_has_entity_name = True
    _attr_name = "Identify"
    _attr_device_class = ButtonDeviceClass.IDENTIFY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: OdelicCoordinator, mac: str) -> None:
        super().__init__(coordinator)
        self._mac = mac.upper()
        self._attr_unique_id = (
            f"odelic_{coordinator.home_id}_{self._mac.replace(':', '').lower()}_identify"
        )

    @property
    def device_info(self) -> DeviceInfo:
        lt = self.coordinator.mesh.lights_by_mac.get(self._mac)
        extra: dict[str, str] = {}
        if self.coordinator.hub_device_id is not None:
            extra["via_device_id"] = self.coordinator.hub_device_id
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.coordinator.home_id}_{self._mac}")},
            name=lt.display_name if lt else f"Odelic {self._mac[-8:]}",
            manufacturer="Odelic",
            model=lt.product_name if lt else "Odelic BLE Light",
            **extra,
        )

    @property
    def available(self) -> bool:
        return self.coordinator.mesh.connected and self._mac in self.coordinator.mesh.lights_by_mac

    async def async_press(self) -> None:
        lt = self.coordinator.mesh.lights_by_mac.get(self._mac)
        if lt is not None:
            await self.coordinator.async_execute(lambda: lt.identify(cycles=2, interval=0.5))


class OdelicIdentifyGroupButton(CoordinatorEntity[OdelicCoordinator], ButtonEntity):
    """Blink an Odelic light group twice to locate its member fixtures."""

    _attr_has_entity_name = True
    _attr_name = "Identify"
    _attr_device_class = ButtonDeviceClass.IDENTIFY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: OdelicCoordinator, group_id: int) -> None:
        super().__init__(coordinator)
        self._group_id = group_id
        self._attr_unique_id = f"odelic_{coordinator.home_id}_group_{group_id}_identify"

    @property
    def device_info(self) -> DeviceInfo:
        grp = self.coordinator.mesh.groups.get(self._group_id)
        extra: dict[str, str] = {}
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
        return self.coordinator.mesh.connected and self._group_id in self.coordinator.mesh.groups

    async def async_press(self) -> None:
        grp = self.coordinator.mesh.groups.get(self._group_id)
        if grp is not None:
            await self.coordinator.async_execute(lambda: grp.identify(cycles=2, interval=0.5))
