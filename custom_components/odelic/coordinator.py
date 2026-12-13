"""Coordinator managing a persistent Odelic BLE Mesh connection for Home Assistant."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_ADAPTER,
    CONF_CENTRAL_ADDRESS,
    CONF_CLIENT_ID,
    CONF_HOME_ID,
    CONF_PASSWORD,
    CONF_POLL_INTERVAL,
    CONF_TRANSPORT,
    DEFAULT_ADAPTER,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_TRANSPORT,
    DOMAIN,
)
from .odelic_lib.exceptions import MeshConnectionError, OdelicError
from .odelic_lib.mesh import OdelicMesh
from .odelic_lib.transport import MeshTransport, create_transport

_LOGGER = logging.getLogger(__name__)

# Number of consecutive missed status polls before treating a silent light as wall-switched OFF
_MISSED_POLLS_OFF_THRESHOLD = 2
# Number of consecutive totally silent polls before assuming the BLE bridge link died silently
_SILENT_POLLS_DISCONNECT_THRESHOLD = 2
# Run a lightweight ping_all every N polls to catch newly wall-powered lights even if MESHINFO was missed
_REPING_EVERY_N_POLLS = 4
# Wait window for broadcast status replies across multi-hop BLE mesh (13+ lights can take ~1.5-2.5s)
_STATUS_POLL_WAIT_SECONDS = 2.5


class OdelicCoordinator(DataUpdateCoordinator[None]):
    """Coordinate persistent BLE mesh connection, status polling, and live push updates."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        *,
        transport: MeshTransport | None = None,
    ) -> None:
        self.entry = entry
        self.home_id: int = int(entry.data[CONF_HOME_ID])
        self.password: str = str(entry.data[CONF_PASSWORD])
        self.adapter: str = str(
            entry.options.get(CONF_ADAPTER, entry.data.get(CONF_ADAPTER, DEFAULT_ADAPTER))
        )
        self.transport_name: str = str(entry.data.get(CONF_TRANSPORT, DEFAULT_TRANSPORT))
        self.central_address: str | None = (
            str(entry.data.get(CONF_CENTRAL_ADDRESS, "")).strip() or None
        )
        client_id_hex = str(entry.data.get(CONF_CLIENT_ID, "")).replace(":", "").strip()
        client_id = bytes.fromhex(client_id_hex) if len(client_id_hex) == 12 else None

        poll_seconds = int(entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{self.home_id}",
            update_interval=timedelta(seconds=max(5, poll_seconds)),
        )

        self._transport = transport or create_transport(
            self.transport_name,
            adapter=self.adapter,
            central_address=self.central_address,
        )
        self.mesh = OdelicMesh(
            self.home_id,
            self.password,
            self._transport,
            client_id=client_id,
        )
        self.mesh.add_listener(self._on_mesh_event)

        self._lock = asyncio.Lock()
        self._closing = False
        self._reconnect_task: asyncio.Task[None] | None = None
        self._rediscover_task: asyncio.Task[None] | None = None
        self._discovery_callbacks: list[Callable[[], None]] = []
        self.hub_device_id: str | None = None

        # Liveness & wall-switch power-cycle tracking
        self._consecutive_silent_polls: int = 0
        self._missed_status_polls: dict[str, int] = {}
        self._poll_counter: int = 0
        self._last_device_count: int = 0
        self._rediscover_dirty: bool = False

    def register_discovery_callback(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Register a callback invoked whenever new lights or groups appear."""
        self._discovery_callbacks.append(callback)

        def _unsub() -> None:
            if callback in self._discovery_callbacks:
                self._discovery_callbacks.remove(callback)

        return _unsub

    def _notify_discovery(self) -> None:
        for cb in list(self._discovery_callbacks):
            try:
                cb()
            except Exception:
                _LOGGER.debug("Discovery callback error", exc_info=True)

    def _on_mesh_event(self, event: str, payload: Any) -> None:
        if event == "disconnected":
            _LOGGER.warning("Odelic mesh disconnected (HomeID=%d)", self.home_id)
            # Clear cached power state so lights that stay unpowered on reconnect don't report ON
            self.mesh.mark_all_lights_off()
            self._missed_status_polls.clear()
            self._consecutive_silent_polls = 0
            self._last_device_count = 0
            self.async_set_updated_data(None)
            if not self._closing:
                self._schedule_reconnect()
        elif event == "mesh_info":
            dev_count = getattr(payload, "device_count", 0)
            if (
                self.mesh.connected
                and self._last_device_count > 0
                and dev_count != self._last_device_count
            ):
                _LOGGER.info(
                    "Odelic mesh device count changed (%d -> %d); scheduling rediscovery",
                    self._last_device_count,
                    dev_count,
                )
                self._schedule_rediscover()
            self._last_device_count = dev_count
        elif event == "unknown_vaddr":
            if self.mesh.connected and not self._closing:
                _LOGGER.debug("Status from unknown vAddr %s; scheduling rediscovery", payload.hex())
                self._schedule_rediscover()
        elif event in ("connected", "light_discovered", "light_updated", "status_updated"):
            if event == "status_updated":
                mac = getattr(payload, "mac", None)
                if mac:
                    # Late status replies arriving after poll_status() returned must clear
                    # missed-poll counters so slow mesh hops never flap a powered light OFF->ON.
                    self._missed_status_polls[mac] = 0
                    self._consecutive_silent_polls = 0
            if event in ("light_discovered", "light_updated"):
                self._notify_discovery()
            self.async_set_updated_data(None)

    def async_start_reconnect(self) -> None:
        """Start the background reconnect loop (e.g. when HA boots while lights are unpowered)."""
        self._schedule_reconnect()

    def _schedule_reconnect(self) -> None:
        if self._closing:
            return
        if self._reconnect_task is not None and not self._reconnect_task.done():
            return
        self._reconnect_task = self.hass.async_create_task(
            self._reconnect_loop(), name=f"odelic_reconnect_{self.home_id}"
        )

    def _schedule_rediscover(self) -> None:
        if self._closing or not self.mesh.connected:
            return
        self._rediscover_dirty = True
        if self._rediscover_task is not None and not self._rediscover_task.done():
            return
        self._rediscover_task = self.hass.async_create_task(
            self._async_rediscover_new_lights(), name=f"odelic_rediscover_{self.home_id}"
        )

    async def _async_rediscover_new_lights(
        self, *, ping_wait: float = 1.5, info_wait: float = 0.8
    ) -> None:
        """Refresh vAddrs, product/group info, and status when wall-switched lights power back on."""
        try:
            passes = 0
            while (
                self._rediscover_dirty and self.mesh.connected and not self._closing and passes < 3
            ):
                self._rediscover_dirty = False
                passes += 1
                async with self._lock:
                    if not self.mesh.connected or self._closing:
                        return
                    await self.mesh.ping_all(wait_seconds=ping_wait)
                    if self.mesh.lights:
                        await self.mesh.fetch_product_ids(wait_seconds=info_wait, only_unknown=True)
                        await self.mesh.fetch_group_ids(wait_seconds=info_wait)
                        any_rx, replied_macs = await self.mesh.poll_status(wait_seconds=info_wait)
                        if any_rx:
                            self._consecutive_silent_polls = 0
                            for mac in replied_macs:
                                self._missed_status_polls[mac] = 0
                    self._notify_discovery()
                    self.async_set_updated_data(None)
        except Exception as exc:
            _LOGGER.debug("Odelic rediscovery failed: %s", exc)

    async def _reconnect_loop(self) -> None:
        """Continuously advertise/wait for lights to regain wall power and rejoin the mesh."""
        timeout_count = 0
        while not self._closing and not self.mesh.connected:
            try:
                _LOGGER.debug(
                    "Waiting for an Odelic light to join mesh (HomeID=%d)...", self.home_id
                )
                # Keep ADV_PHONE active in 25s windows so wall-switched lights connect within seconds
                # while keeping the lock responsive to manual Refresh / turn_on calls.
                await self.async_connect_and_discover(timeout=25.0)
                if not self.mesh.connected:
                    # Link dropped mid-discovery; keep loop alive instead of exiting disconnected
                    _LOGGER.debug("Odelic mesh dropped during post-reconnect discovery; retrying")
                    await asyncio.sleep(2.0)
                    continue
                _LOGGER.info(
                    "Reconnected to Odelic mesh via %s (%d lights)",
                    self.mesh.bridge_mac,
                    len(self.mesh.lights),
                )
                return
            except MeshConnectionError:
                timeout_count += 1
                if timeout_count == 1 or timeout_count % 20 == 0:
                    _LOGGER.info(
                        "Still waiting for an Odelic light to join mesh (HomeID=%d, attempts=%d)",
                        self.home_id,
                        timeout_count,
                    )
                # Normal when all lights are powered off at the wall switch; re-advertise quickly
                await asyncio.sleep(3.0)
            except Exception as exc:
                _LOGGER.warning("Odelic reconnect error (retrying in 15s): %s", exc)
                await asyncio.sleep(15.0)

    async def async_start(self) -> None:
        """Connect to the mesh and run initial discovery."""
        self._closing = False
        await self.async_connect_and_discover(timeout=25.0)

    async def async_connect_and_discover(
        self,
        *,
        timeout: float = 25.0,
        ping_wait: float = 2.5,
        info_wait: float = 1.0,
    ) -> None:
        """Connect (if disconnected) and discover lights, product IDs, groups, and status."""
        async with self._lock:
            just_connected = False
            if not self.mesh.connected:
                # Ensure lights that are currently unpowered start cleanly as OFF, not stale ON
                self.mesh.mark_all_lights_off()
                self._missed_status_polls.clear()
                self._consecutive_silent_polls = 0
                await self.mesh.connect(timeout=timeout)
                just_connected = True
            await self.mesh.ping_all(wait_seconds=ping_wait)
            if self.mesh.lights:
                await self.mesh.fetch_product_ids(
                    wait_seconds=info_wait, only_unknown=not just_connected
                )
                await self.mesh.fetch_group_ids(wait_seconds=info_wait)
                any_rx, replied_macs = await self.mesh.poll_status(wait_seconds=info_wait)
                if any_rx:
                    self._consecutive_silent_polls = 0
                    for mac in replied_macs:
                        self._missed_status_polls[mac] = 0
            self._last_device_count = self.mesh.reported_device_count
            self._notify_discovery()
            self.async_set_updated_data(None)

    async def async_ensure_connected(self, timeout: float = 20.0) -> None:
        """Ensure the BLE mesh is connected before sending a command."""
        if self.mesh.connected:
            return
        async with self._lock:
            if not self.mesh.connected:
                await self.mesh.connect(timeout=timeout)
                if not self.mesh.lights:
                    await self.mesh.discover(ping_wait=2.0, info_wait=1.0, fetch_status=True)
                    self._notify_discovery()

    async def async_execute(self, action: Callable[[], Awaitable[Any]]) -> Any:
        """Serialize a mesh command under the coordinator lock, retrying once on transient drop."""
        async with self._lock:
            for attempt in range(2):
                if not self.mesh.connected:
                    self._missed_status_polls.clear()
                    self._consecutive_silent_polls = 0
                    await self.mesh.connect(timeout=20.0)
                    if not self.mesh.lights:
                        await self.mesh.discover(ping_wait=2.0, info_wait=1.0, fetch_status=True)
                        self._notify_discovery()
                    else:
                        # Refresh vAddrs and power status in background after reconnect
                        self._schedule_rediscover()
                try:
                    result = await action()
                    break
                except MeshConnectionError:
                    if attempt == 1:
                        raise
                    _LOGGER.warning("Odelic command failed due to dropped link; reconnecting once")
                    await self.mesh.disconnect(close_transport=False)
        self.async_set_updated_data(None)
        return result

    async def _async_update_data(self) -> None:
        """Periodic status poll: syncs remote/wall-switch changes and detects dead links."""
        if self._closing:
            return
        if not self.mesh.connected:
            # Let _reconnect_loop own reconnection without fighting over self._lock
            self._schedule_reconnect()
            return

        self._poll_counter += 1
        try:
            async with self._lock:
                if not self.mesh.connected:
                    return
                # Periodically re-ping to pick up lights whose wall switch was turned back on
                if self._poll_counter % _REPING_EVERY_N_POLLS == 0:
                    await self.mesh.ping_all(wait_seconds=1.5)
                    await self.mesh.fetch_product_ids(wait_seconds=0.5, only_unknown=True)
                    await self.mesh.fetch_group_ids(wait_seconds=0.5)
                    self._notify_discovery()

                any_rx, replied_macs = await self.mesh.poll_status(
                    wait_seconds=_STATUS_POLL_WAIT_SECONDS
                )

                if not any_rx:
                    self._consecutive_silent_polls += 1
                    _LOGGER.debug(
                        "Odelic status poll received 0 responses (%d/%d)",
                        self._consecutive_silent_polls,
                        _SILENT_POLLS_DISCONNECT_THRESHOLD,
                    )
                    if self._consecutive_silent_polls >= _SILENT_POLLS_DISCONNECT_THRESHOLD:
                        _LOGGER.warning(
                            "Odelic mesh unresponsive for %d polls; resetting BLE connection",
                            self._consecutive_silent_polls,
                        )
                        self.mesh.mark_all_lights_off()
                        self._missed_status_polls.clear()
                        self._consecutive_silent_polls = 0
                        await self.mesh.disconnect(close_transport=False)
                        return
                else:
                    self._consecutive_silent_polls = 0
                    for light in self.mesh.lights:
                        if light.mac in replied_macs:
                            self._missed_status_polls[light.mac] = 0
                        else:
                            missed = self._missed_status_polls.get(light.mac, 0) + 1
                            self._missed_status_polls[light.mac] = missed
                            if missed >= _MISSED_POLLS_OFF_THRESHOLD and light.is_on is not False:
                                _LOGGER.debug(
                                    "Odelic light %s missed %d status polls; marking OFF",
                                    light.mac,
                                    missed,
                                )
                                light.is_on = False
        except MeshConnectionError as exc:
            _LOGGER.warning("Odelic status poll lost connection: %s", exc)
            async with self._lock:
                self.mesh.mark_all_lights_off()
                self._missed_status_polls.clear()
                self._consecutive_silent_polls = 0
                await self.mesh.disconnect(close_transport=False)
            self._schedule_reconnect()
        except OdelicError as exc:
            raise UpdateFailed(f"Odelic mesh status poll failed: {exc}") from exc

    async def async_shutdown(self) -> None:
        """Cleanly exit the mesh and stop background tasks."""
        self._closing = True
        for task in (self._reconnect_task, self._rediscover_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._reconnect_task = None
        self._rediscover_task = None
        async with self._lock:
            await self.mesh.disconnect()
        await super().async_shutdown()
