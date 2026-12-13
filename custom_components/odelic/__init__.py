"""Odelic BLE Mesh integration for Home Assistant."""

from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from .const import (
    DOMAIN,
    SERVICE_ASSIGN_GROUP,
    SERVICE_RECALL_SCENE,
    SERVICE_SAVE_SCENE,
)
from .coordinator import OdelicCoordinator
from .odelic_lib.exceptions import MeshConnectionError, OdelicError
from .odelic_lib.protocol import BROADCAST_ADDRESS

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.LIGHT, Platform.BUTTON]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_ASSIGN_GROUP_SCHEMA = vol.Schema(
    {
        vol.Required("light"): str,
        vol.Required("group_id"): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
        vol.Optional("verify", default=True): bool,
    }
)

_SCENE_SCHEMA = vol.Schema(
    {
        vol.Required("scene_id"): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
        vol.Optional("light"): str,
    }
)


async def async_setup(hass: HomeAssistant, _config: dict) -> bool:
    """Register domain services when the integration is loaded."""
    _async_register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Odelic BLE Mesh from a config entry."""
    coordinator = OdelicCoordinator(hass, entry)
    waiting_for_lights = False
    try:
        await coordinator.async_start()
    except MeshConnectionError as exc:
        # Normal if HA boots overnight while all lights are powered off at the wall switch:
        # keep the coordinator and registered BlueZ GATT app alive instead of tearing down
        # and cycling RegisterApplication/UnregisterApplication on ConfigEntryNotReady retries.
        _LOGGER.info(
            "No Odelic lights responded during startup (HomeID=%d: %s); "
            "waiting in background for lights to regain power",
            coordinator.home_id,
            exc,
        )
        waiting_for_lights = True
    except OdelicError as exc:
        await coordinator.async_shutdown()
        raise ConfigEntryNotReady(
            f"Could not join Odelic mesh {coordinator.home_id}: {exc}"
        ) from exc

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    # Register hub device in device registry
    dev_reg = dr.async_get(hass)
    hub_device = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"hub_{coordinator.home_id}")},
        manufacturer="Odelic",
        name=f"Odelic Mesh ({coordinator.home_id})",
        model="BLE Mesh Hub",
    )
    coordinator.hub_device_id = getattr(hub_device, "id", None)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if waiting_for_lights:
        coordinator.async_start_reconnect()

    async def _on_ha_stop(_event: Event) -> None:
        await coordinator.async_shutdown()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _on_ha_stop))
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))

    _async_register_services(hass)
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload an Odelic BLE Mesh config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    coordinator: OdelicCoordinator | None = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    if coordinator is not None:
        await coordinator.async_shutdown()

    if not hass.data.get(DOMAIN):
        for srv in (SERVICE_ASSIGN_GROUP, SERVICE_SAVE_SCENE, SERVICE_RECALL_SCENE):
            if hass.services.has_service(DOMAIN, srv):
                hass.services.async_remove(DOMAIN, srv)

    return unload_ok


def _get_coordinators(hass: HomeAssistant) -> list[OdelicCoordinator]:
    return list(hass.data.get(DOMAIN, {}).values())


def _async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_ASSIGN_GROUP):
        return

    async def _handle_assign_group(call: ServiceCall) -> None:
        light_id = str(call.data["light"]).strip()
        if not light_id:
            raise HomeAssistantError("Light identifier must not be empty")
        group_id = int(call.data["group_id"])
        verify = bool(call.data.get("verify", True))
        for coord in _get_coordinators(hass):
            light = coord.mesh.find_light(light_id)
            if light is not None:
                ok = await coord.async_execute(
                    lambda lt=light: lt.set_group(group_id, verify=verify)
                )
                if verify and not ok:
                    raise HomeAssistantError(
                        f"Timed out verifying group {group_id} assignment for Odelic light {light.mac}"
                    )
                _LOGGER.info(
                    "Assigned Odelic light %s to group %d (verified=%s)",
                    light.mac,
                    group_id,
                    ok,
                )
                return
        raise HomeAssistantError(f"Odelic light {light_id!r} not found on any configured mesh")

    async def _handle_scene(call: ServiceCall, *, save: bool) -> None:
        scene_id = int(call.data["scene_id"])
        light_id: str | None = call.data.get("light")
        coords = _get_coordinators(hass)
        if not coords:
            raise HomeAssistantError("No Odelic BLE mesh is configured")
        for coord in coords:
            dest = BROADCAST_ADDRESS
            if light_id:
                light = coord.mesh.find_light(light_id)
                if light is None:
                    continue
                dest = light.vaddr
            if save:
                await coord.async_execute(
                    lambda c=coord, d=dest: c.mesh.save_scene(scene_id, destination=d)
                )
            else:
                await coord.async_execute(
                    lambda c=coord, d=dest: c.mesh.recall_scene(scene_id, destination=d)
                )
            if light_id:
                return
        if light_id:
            raise HomeAssistantError(f"Odelic light {light_id!r} not found")

    async def _handle_save_scene(call: ServiceCall) -> None:
        await _handle_scene(call, save=True)

    async def _handle_recall_scene(call: ServiceCall) -> None:
        await _handle_scene(call, save=False)

    hass.services.async_register(
        DOMAIN, SERVICE_ASSIGN_GROUP, _handle_assign_group, schema=_ASSIGN_GROUP_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SAVE_SCENE, _handle_save_scene, schema=_SCENE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_RECALL_SCENE, _handle_recall_scene, schema=_SCENE_SCHEMA
    )
