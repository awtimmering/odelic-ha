"""High-level light and group models for Odelic BLE mesh."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .protocol import (
    CEILING_PRODUCT_CODES,
    RGB_PRODUCT_CODES,
    SENSOR_PRODUCT_CODES,
    color_temp_to_kelvin,
    kelvin_to_color_temp,
    product_name,
)

if TYPE_CHECKING:
    from .mesh import OdelicMesh


@dataclass
class OdelicLight:
    """Represents a single physical device on the Odelic BLE mesh."""

    mac: str
    vaddr: bytes
    mesh: OdelicMesh | None = field(default=None, repr=False, compare=False)
    product_code: int = 0
    version_product: int = 0
    version_major: int = 0
    version_minor: int = 0
    group_id: int = 255  # 255 = ungrouped
    group_new: bool = False
    is_on: bool | None = None
    brightness: int | None = None  # 0..100
    color_temp: int | None = None  # 0..100 (0=warm, 100=cool)
    rgb: tuple[int, int, int] | None = None
    name: str | None = None
    lc615_mode: int = 0

    @property
    def vaddr_hex(self) -> str:
        return self.vaddr.hex()

    @property
    def firmware_version(self) -> str:
        return f"{self.version_product}.{self.version_major}.{self.version_minor}"

    @property
    def product_name(self) -> str:
        return product_name(self.product_code)

    @property
    def display_name(self) -> str:
        return self.name or f"{self.product_name} ({self.mac[-8:]})"

    @property
    def supports_rgb(self) -> bool:
        return self.product_code in RGB_PRODUCT_CODES

    @property
    def is_ceiling(self) -> bool:
        return self.product_code in CEILING_PRODUCT_CODES

    @property
    def is_sensor(self) -> bool:
        return self.product_code in SENSOR_PRODUCT_CODES

    @property
    def supports_color_temp(self) -> bool:
        return not self.is_sensor

    @property
    def color_temp_kelvin(self) -> int | None:
        if self.color_temp is None:
            return None
        return color_temp_to_kelvin(self.color_temp)

    def _require_mesh(self) -> OdelicMesh:
        if self.mesh is None:
            raise RuntimeError("Light is not attached to an OdelicMesh session")
        return self.mesh

    async def turn_on(self) -> None:
        await self._require_mesh().set_light_power(self.vaddr, True)
        self.is_on = True

    async def turn_off(self) -> None:
        await self._require_mesh().set_light_power(self.vaddr, False)
        self.is_on = False

    async def set_state(
        self,
        *,
        brightness: int | None = None,
        color_temp: int | None = None,
        kelvin: int | None = None,
    ) -> None:
        """Set brightness (0..100) and/or color temperature (0..100 or Kelvin)."""
        target_b = brightness if brightness is not None else (self.brightness or 100)
        if kelvin is not None:
            target_c = kelvin_to_color_temp(kelvin)
        elif color_temp is not None:
            target_c = color_temp
        else:
            target_c = self.color_temp if self.color_temp is not None else 50

        await self._require_mesh().set_light_cct(self.vaddr, target_b, target_c)
        self.is_on = target_b > 0
        if target_b > 0:
            self.brightness = target_b
            self.color_temp = target_c

    async def set_brightness(self, brightness: int) -> None:
        await self.set_state(brightness=brightness)

    async def set_color_temp(self, color_temp: int) -> None:
        await self.set_state(color_temp=color_temp)

    async def set_color_temp_kelvin(self, kelvin: int) -> None:
        await self.set_state(kelvin=kelvin)

    async def set_nightlight(self, level: int = 0) -> None:
        await self._require_mesh().set_light_nightlight(
            self.vaddr, level=level, is_ceiling=self.is_ceiling
        )
        self.is_on = True

    async def set_rgb(self, r: int, g: int, b: int) -> None:
        await self._require_mesh().set_light_rgb(self.vaddr, r, g, b)
        self.is_on = True
        self.rgb = (r, g, b)

    async def set_rgb_loop(self, enabled: bool) -> None:
        await self._require_mesh().set_light_rgb_loop(self.vaddr, enabled)

    async def set_group(
        self, group_id: int, *, verify: bool = False, verify_timeout: float = 2.0
    ) -> bool:
        ok = await self._require_mesh().assign_light_to_group(
            self.vaddr, group_id, verify=verify, verify_timeout=verify_timeout
        )
        self.group_id = group_id
        return ok

    async def identify(self, *, cycles: int = 2, interval: float = 0.6) -> None:
        """Flash this light to locate it physically, then restore its prior power state."""
        await self._require_mesh().identify_light(self.vaddr, cycles=cycles, interval=interval)

    async def save_scene(self, scene_id: int) -> None:
        await self._require_mesh().save_scene(scene_id, destination=self.vaddr)

    async def recall_scene(self, scene_id: int) -> None:
        await self._require_mesh().recall_scene(scene_id, destination=self.vaddr)

    async def refresh_status(self) -> None:
        await self._require_mesh().request_status(destination=self.vaddr)


@dataclass
class OdelicGroup:
    """Represents a logical group of Odelic lights (group_id 0..254)."""

    group_id: int
    mesh: OdelicMesh | None = field(default=None, repr=False, compare=False)
    name: str | None = None
    lights: list[OdelicLight] = field(default_factory=list)
    is_on: bool | None = None
    brightness: int | None = None
    color_temp: int | None = None

    @property
    def display_name(self) -> str:
        return self.name or f"Group {self.group_id}"

    @property
    def has_ceiling_lights(self) -> bool:
        return any(light.is_ceiling for light in self.lights)

    @property
    def has_rgb_lights(self) -> bool:
        return any(light.supports_rgb for light in self.lights)

    def _require_mesh(self) -> OdelicMesh:
        if self.mesh is None:
            raise RuntimeError("Group is not attached to an OdelicMesh session")
        return self.mesh

    async def turn_on(self) -> None:
        await self._require_mesh().set_group_power(self.group_id, True)
        self.is_on = True
        for light in self.lights:
            light.is_on = True

    async def turn_off(self) -> None:
        await self._require_mesh().set_group_power(self.group_id, False)
        self.is_on = False
        for light in self.lights:
            light.is_on = False

    async def set_state(
        self,
        *,
        brightness: int | None = None,
        color_temp: int | None = None,
        kelvin: int | None = None,
    ) -> None:
        target_b = brightness if brightness is not None else (self.brightness or 100)
        if kelvin is not None:
            target_c = kelvin_to_color_temp(kelvin)
        elif color_temp is not None:
            target_c = color_temp
        else:
            target_c = self.color_temp if self.color_temp is not None else 50

        await self._require_mesh().set_group_cct(self.group_id, target_b, target_c)
        self.is_on = target_b > 0
        if target_b > 0:
            self.brightness = target_b
            self.color_temp = target_c
            for light in self.lights:
                light.is_on = True
                light.brightness = target_b
                light.color_temp = target_c
        else:
            for light in self.lights:
                light.is_on = False

    async def set_brightness(self, brightness: int) -> None:
        await self.set_state(brightness=brightness)

    async def set_color_temp(self, color_temp: int) -> None:
        await self.set_state(color_temp=color_temp)

    async def set_color_temp_kelvin(self, kelvin: int) -> None:
        await self.set_state(kelvin=kelvin)

    async def set_nightlight(self, level: int = 0) -> None:
        await self._require_mesh().set_group_nightlight(
            self.group_id, level=level, is_ceiling=self.has_ceiling_lights
        )
        self.is_on = True
        for light in self.lights:
            light.is_on = True

    async def set_rgb(self, r: int, g: int, b: int) -> None:
        await self._require_mesh().set_group_rgb(self.group_id, r, g, b)
        self.is_on = True
        for light in self.lights:
            if light.supports_rgb:
                light.is_on = True
                light.rgb = (r, g, b)

    async def set_rgb_loop(self, enabled: bool) -> None:
        await self._require_mesh().set_group_rgb_loop(self.group_id, enabled)

    async def identify(self, *, cycles: int = 2, interval: float = 0.6) -> None:
        """Flash all lights in this group to locate them physically."""
        await self._require_mesh().identify_group(self.group_id, cycles=cycles, interval=interval)

    async def add_light(self, light: OdelicLight, *, verify: bool = False) -> bool:
        ok = await light.set_group(self.group_id, verify=verify)
        if light not in self.lights:
            self.lights.append(light)
        return ok

    async def remove_light(self, light: OdelicLight) -> None:
        await self._require_mesh().remove_light_from_group(light.vaddr, self.group_id)
        light.group_id = 255
        if light in self.lights:
            self.lights.remove(light)
