"""Protocol constants, packet builders, and response parsers for Odelic BLE mesh."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

from .exceptions import ProtocolError

# ---------------------------------------------------------------------------
# BLE GATT UUIDs
# ---------------------------------------------------------------------------


class PERIPHERAL_UUID:
    """GATT Server UUIDs hosted by the controller in Peripheral mode.

    Used by standard Odelic BLE mesh lights.
    """

    SERVICE = "0000ffd0-0000-1000-8000-00805f9b34fb"
    WRITE_READ = "0000ffd1-0000-1000-8000-00805f9b34fb"  # Lights write -> controller
    NOTIFY = "0000ffd2-0000-1000-8000-00805f9b34fb"  # Controller notifies -> lights
    CCCD = "00002902-0000-1000-8000-00805f9b34fb"


class CENTRAL_UUID:
    """GATT Client UUIDs exposed by connectable lights / dongles in Central mode."""

    SERVICE = "9e5d1e47-5c13-43a0-8635-82adffc0386f"
    WRITE = "9e5d1e47-5c13-43a0-8635-82adffc1386f"
    NOTIFY = "9e5d1e47-5c13-43a0-8635-82adffc2386f"
    CCCD = "00002902-0000-1000-8000-00805f9b34fb"


# BLE Manufacturer Company IDs
COMPANY_ID_PHONE = 0x0000  # Used when controller advertises
COMPANY_ID_LIGHT = 0xFFFF  # Used when lights advertise


# ---------------------------------------------------------------------------
# Protocol Enums & Constants
# ---------------------------------------------------------------------------


class ADV_MARKER:
    """Advertisement header markers inside Manufacturer Specific Data."""

    STANDARD = 0xC0
    FLOW_CONTROL = 0xBF
    MAGIC = 0xFF


class ADV_TYPE(IntEnum):
    """BLE mesh advertisement type codes."""

    SINGLE = 0x01
    BROADCAST = 0x02
    CONTROLLER_JOIN = 0x05
    CONNECTABLE = 0x82


class PACKET_TYPE(IntEnum):
    """Top-level BLE mesh GATT PDU types (byte 0)."""

    CMD = 0x01
    RESPONSE = 0x02
    DATA_EVENT = 0x03
    MESH_EVENT = 0x04
    ENCRYPTED_DATA_EVENT = 0x06


class CMD_ID(IntEnum):
    """Command sub-types (byte 1 when byte 0 == PACKET_TYPE.CMD)."""

    GET_PASSWORD = 0x00
    WELCOME = 0x01
    BROADCAST_MESHINFO = 0x02
    GET_VIRTUAL_ADDR = 0x0A
    SET_LINK = 0x10  # Sent to secondary/backup lights after WELCOME
    EXIT_MESH = 0x15  # Followed by 0x55 -> b"\x01\x15\x55"
    CENTRAL_LOGIN = 0x16
    PERIPHERAL_LOGIN = 0x19  # Encrypted peripheral login challenge
    CENTRAL_GET_PWD = 0x20  # Sent by central after GATT ready
    SEND_SEGMENT = 0x21


class CHANNEL(IntEnum):
    """DATA_EVENT channel byte (offset 5)."""

    CONTROL = 0x20  # Standard unicast and group control channel
    RESPONSE_MAIN = 0x24  # Light responses (CCT / group / status)
    RESPONSE_ALT = 0x25  # Alternate light response channel (RGB product ID)
    BROADCAST_CONTROL = 0x2A  # Broadcast all-lights control channel
    PING_REQUEST = 0xFE
    PING_RESPONSE = 0xFF


class MSG_ID(IntEnum):
    """Odelic application-layer message IDs (offset 10 in DATA_EVENT)."""

    REQUEST_PRODUCT_ID = 0x02
    ASSIGN_GROUP = 0x30
    REMOVE_GROUP = 0x31
    STATUS_ALT = 0x35
    SCENE_SAVE = 0x40
    SCENE_RECALL = 0x42
    REQUEST_STATUS = 0x70
    STATUS_MAIN = 0x71
    PRODUCT_ID_RESPONSE = 0x80
    RGB_LOOP_SINGLE = 0xB4
    RGB_LOOP_GROUP = 0xB5
    LIGHT_CONTROL = 0xC0
    GROUP_CONTROL = 0xC1
    RGB_SINGLE = 0xC3
    RGB_GROUP = 0xC4
    GROUP_NIGHTLIGHT_CEILING = 0xC5
    REQUEST_GROUP_ID = 0xD0
    GROUP_ID_RESPONSE = 0xD7


class PRODUCT_CODE(IntEnum):
    """Odelic product codes."""

    UNKNOWN = 0x00
    LED_LINE = 0x01
    LED_SQUARE = 0x02
    LED_TUBE = 0x03
    LED_CEILING_6 = 0x04
    LED_CEILING_8 = 0x05
    LED_CEILING_10 = 0x06
    LED_CEILING_12 = 0x07
    LED_CEILING_14 = 0x08
    LED_CEILING_8_450 = 0x09
    LED_CEILING_12_450 = 0x0A
    LC611 = 0x0B
    LC612 = 0x0C
    LC613 = 0x0D
    LC614 = 0x0E
    LC615 = 0x0F
    CCT = 0x10
    RGB = 0x11
    INDIRECT_600 = 0x12
    INDIRECT_1200 = 0x13
    DOWNLIGHT_60 = 0x14
    DOWNLIGHT_100 = 0x15
    HIGH_DESIGN_CEILING_8 = 0x16
    HIGH_DESIGN_CEILING_12 = 0x17
    HIGH_DESIGN_RGB_8 = 0x18
    HIGH_DESIGN_RGB_12 = 0x19
    LED_450 = 0x1A
    BRIGHTNESS_SENSOR = 0x1B
    HUMAN_SENSOR = 0x1C
    INTERFACE = 0x1D
    PORCH_SENSOR = 0x1E
    RGB_INDIRECT_600 = 0x27
    RGB_INDIRECT_1200 = 0x28
    FLAT_PLATE_500 = 0x2B
    RGB_INDIRECT_900 = 0x3F
    RGB_BLE_DRIVER = 0x49
    DONGLE = 0x4A
    LED_CEILING_RGB_8 = 0x56
    LED_CEILING_RGB_12 = 0x57
    LC632 = 0x8E


PRODUCT_NAMES: dict[int, str] = {
    0x00: "Unknown",
    0x01: "LED Line",
    0x02: "LED Square",
    0x03: "LED Tube",
    0x04: "LED Ceiling (6 tatami)",
    0x05: "LED Ceiling (8 tatami)",
    0x06: "LED Ceiling (10 tatami)",
    0x07: "LED Ceiling (12 tatami)",
    0x08: "LED Ceiling (14 tatami)",
    0x09: "LED Ceiling 450 (8)",
    0x0A: "LED Ceiling 450 (12)",
    0x0B: "LC611 Dimmer Switch",
    0x0C: "LC612 Switch",
    0x0D: "LC613 Switch",
    0x0E: "LC614 Switch",
    0x0F: "LC615 4ch Controller",
    0x10: "CCT Light",
    0x11: "RGB Light",
    0x12: "Indirect 600mm",
    0x13: "Indirect 1200mm",
    0x14: "Downlight 60W",
    0x15: "Downlight 100W",
    0x16: "High-Design Ceiling (8)",
    0x17: "High-Design Ceiling (12)",
    0x18: "High-Design RGB Ceiling (8)",
    0x19: "High-Design RGB Ceiling (12)",
    0x1A: "LED 450",
    0x1B: "Brightness Sensor",
    0x1C: "Human Sensor",
    0x1D: "Communication Interface",
    0x1E: "Porch Human Sensor",
    0x27: "RGB Indirect 600mm",
    0x28: "RGB Indirect 1200mm",
    0x2B: "Flat Plate 500mm",
    0x3F: "RGB Indirect 900mm",
    0x49: "RGB BLE Driver",
    0x4A: "BLE Dongle",
    0x56: "RGB Ceiling (8)",
    0x57: "RGB Ceiling (12)",
    0x8E: "LC632 Controller",
}

RGB_PRODUCT_CODES = frozenset({0x11, 0x18, 0x19, 0x27, 0x28, 0x3F, 0x49, 0x56, 0x57})
CEILING_PRODUCT_CODES = frozenset(
    {
        0x04,
        0x05,
        0x06,
        0x07,
        0x08,
        0x09,
        0x0A,
        0x16,
        0x17,
        0x18,
        0x19,
        0x56,
        0x57,
    }
)
SENSOR_PRODUCT_CODES = frozenset({0x1B, 0x1C, 0x1E})

# Special Odelic control byte values (used in color_idx / dim_idx positions)
POWER_OFF_VALUE = 50  # 0x32
POWER_ON_VALUE = 55  # 0x37
FULL_POWER_VALUE = 60  # 0x3C (used by LC615 full preset)

# Kelvin range for Odelic tunable white (standard Japanese residential CCT)
MIN_KELVIN = 2700
MAX_KELVIN = 6500

# Fixed control packets
BROADCAST_ADDRESS = b"\xff\xff\xff\xff"
EXIT_CMD = bytes([PACKET_TYPE.CMD, CMD_ID.EXIT_MESH, 0x55])  # 01 15 55
SET_LINK_CMD = bytes([PACKET_TYPE.CMD, CMD_ID.SET_LINK])  # 01 10
CENTRAL_GET_PWD_CMD = bytes([PACKET_TYPE.CMD, CMD_ID.CENTRAL_GET_PWD])  # 01 20


# ---------------------------------------------------------------------------
# Conversion Helpers (Brightness / Color Temperature / RGB / MAC)
# ---------------------------------------------------------------------------


def product_name(product_code: int) -> str:
    """Return human-readable product name for an Odelic product code."""
    return PRODUCT_NAMES.get(product_code, f"Product 0x{product_code:02X}")


def format_mac_reversed(raw6: bytes) -> str:
    """Convert 6 little-endian MAC bytes (as sent on the wire) to ``AA:BB:CC:DD:EE:FF``."""
    if len(raw6) != 6:
        raise ValueError("MAC bytes must be 6 bytes")
    return ":".join(f"{b:02X}" for b in reversed(raw6))


def parse_mac_bytes(mac: str) -> bytes:
    """Parse ``AA:BB:CC:DD:EE:FF`` into 6 big-endian bytes."""
    cleaned = mac.replace(":", "").replace("-", "").replace(" ", "").upper()
    if len(cleaned) != 12:
        raise ValueError(f"Invalid MAC address: {mac!r}")
    return bytes.fromhex(cleaned)


def brightness_to_dim_index(brightness: int) -> int:
    """Convert brightness percentage (0..100) to Odelic inverted dim index (19..0).

    Mapping:
        dim_idx = clamp(20 - round(brightness / 5), 0, 19)
        5% -> 19 (dimmest), 50% -> 10, 100% -> 0 (brightest)
    """
    if not 0 <= brightness <= 100:
        raise ValueError("brightness must be between 0 and 100")
    return min(19, max(0, 20 - round(brightness / 5)))


def dim_index_to_brightness(dim_idx: int) -> int:
    """Convert Odelic dim index (0..19) back to brightness percentage (5..100)."""
    clamped = min(19, max(0, dim_idx))
    return max(5, 100 - clamped * 5)


def color_temp_to_index(color_temp: int) -> int:
    """Convert color temperature percentage (0=warmest..100=coolest) to index (0..20)."""
    if not 0 <= color_temp <= 100:
        raise ValueError("color_temp must be between 0 and 100")
    return min(20, max(0, round(color_temp / 5)))


def index_to_color_temp(color_idx: int) -> int:
    """Convert Odelic color index (0..20) to percentage (0..100)."""
    clamped = min(20, max(0, color_idx))
    return clamped * 5


def kelvin_to_color_temp(kelvin: int) -> int:
    """Map Kelvin (2700..6500K) to Odelic color temp percentage (0..100)."""
    clamped = min(MAX_KELVIN, max(MIN_KELVIN, kelvin))
    return round((clamped - MIN_KELVIN) * 100 / (MAX_KELVIN - MIN_KELVIN))


def color_temp_to_kelvin(color_temp: int) -> int:
    """Map Odelic color temp percentage (0..100) to Kelvin (2700..6500K)."""
    clamped = min(100, max(0, color_temp))
    return round(MIN_KELVIN + (clamped / 100) * (MAX_KELVIN - MIN_KELVIN))


def rgb_to_odelic_color_code(r: int, g: int, b: int) -> int:
    """Convert RGB (0..255 each) to Odelic's hue-ring color code (1786..1900).

    Maps saturated hue positions around 6 RGB wheel segments of 19 steps each.
    Non-saturated inputs are normalized to the saturated color wheel first.
    """
    if not all(0 <= c <= 255 for c in (r, g, b)):
        raise ValueError("RGB values must be between 0 and 255")

    hi = max(r, g, b)
    lo = min(r, g, b)
    if hi == lo:
        return 1786  # Neutral/white fallback to start of ring

    # Normalize onto the pure hue perimeter so one channel is 255 and one is 0
    span = hi - lo
    nr = round((r - lo) * 255 / span)
    ng = round((g - lo) * 255 / span)
    nb = round((b - lo) * 255 / span)

    if nr == 255 and ng == 0 and nb == 0:
        return 1786
    if nr == 0 and ng == 255 and nb == 0:
        return 1824
    if nr == 0 and ng == 0 and nb == 255:
        return 1862

    code = 1786
    if nr != 0 and ng != 0:
        if nr == 255:
            code = (ng * 19) // 255 + 1786
        elif ng == 255:
            code = ((255 - nr) * 19) // 255 + 1805
    elif ng != 0 and nb != 0:
        if ng == 255:
            code = (nb * 19) // 255 + 1824
        elif nb == 255:
            code = ((255 - ng) * 19) // 255 + 1843
    elif nb != 0 and nr != 0:
        if nb == 255:
            code = (nr * 19) // 255 + 1862
        elif nr == 255:
            code = ((255 - nb) * 19) // 255 + 1881
    return code


# ---------------------------------------------------------------------------
# Parsed Packet Data Structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DataEventPacket:
    """Decoded ``DATA_EVENT`` (type ``0x03``) packet."""

    destination: bytes  # 4 bytes
    channel: int  # 1 byte
    payload: bytes  # bytes[6:]

    @property
    def is_broadcast(self) -> bool:
        return self.destination == BROADCAST_ADDRESS

    @property
    def source(self) -> bytes | None:
        return self.payload[:4] if len(self.payload) >= 4 else None

    @property
    def message_id(self) -> int | None:
        return self.payload[4] if len(self.payload) >= 5 else None

    @property
    def body(self) -> bytes:
        return self.payload[5:] if len(self.payload) > 5 else b""


@dataclass(frozen=True)
class MeshInfoEvent:
    """Parsed ``CMD_ID.BROADCAST_MESHINFO`` (``01 02 <root_mac:6> <dev_num:2>``)."""

    root_mac: str
    device_count: int


@dataclass(frozen=True)
class PingResponse:
    """Parsed ping response on channel ``0xFF`` (20 bytes)."""

    mac: str
    vaddr: bytes
    version_product: int
    version_major: int
    version_minor: int

    @property
    def firmware_version(self) -> str:
        return f"{self.version_product}.{self.version_major}.{self.version_minor}"

    @property
    def group_new(self) -> bool:
        """True if light supports the 6-byte extended group bitmask."""
        return (
            self.version_product == 20307 and self.version_major >= 3 and self.version_minor >= 4
        ) or (self.version_product == 20308 and self.version_major >= 2 and self.version_minor >= 6)


@dataclass(frozen=True)
class ProductIdResponse:
    """Parsed product ID response (``MSG_ID.ID_PERIPHERAL = 0x80``)."""

    vaddr: bytes
    mac: str
    product_code: int
    lc615_mode: int = 0


@dataclass(frozen=True)
class GroupIdResponse:
    """Parsed group ID response (``MSG_ID.GROUP_RESPONSE = 0xD7``)."""

    vaddr: bytes
    group_id: int  # 0..254, or 255 for ungrouped


@dataclass(frozen=True)
class LightStatusResponse:
    """Parsed status response (``MSG_ID.STATUS_MAIN = 0x71`` or ``0x35``)."""

    vaddr: bytes
    is_on: bool
    brightness: int | None  # 0..100 when available
    color_temp: int | None  # 0..100 when available
    raw_color: int
    raw_dim: int


@dataclass(frozen=True)
class LightAdvertisement:
    """Parsed passive BLE advertisement from an Odelic light."""

    adv_type: int
    home_id: int
    root_mac: str | None = None
    is_connectable: bool = False


# ---------------------------------------------------------------------------
# Advertisement Builders & Parsers
# ---------------------------------------------------------------------------


def build_adv_manufacturer_payload(
    adv_type: int, payload: bytes, flow_control: bool = False
) -> bytes:
    """Build Manufacturer Data payload for company ID ``0x0000``."""
    marker1 = ADV_MARKER.FLOW_CONTROL if flow_control else ADV_MARKER.STANDARD
    return bytes([marker1, ADV_MARKER.MAGIC, adv_type & 0xFF]) + payload


def build_phone_advertisement(home_id: int, client_id: bytes, flow_control: bool = False) -> bytes:
    """Build the controller join (0x05) manufacturer payload to invite a light to connect.

    Format:
        ``c0 ff 05 <home_id_4B_LE> <client_id_6B>``
    """
    if len(client_id) != 6:
        raise ValueError("client_id must be 6 bytes")
    payload = home_id.to_bytes(4, "little") + client_id
    return build_adv_manufacturer_payload(
        ADV_TYPE.CONTROLLER_JOIN, payload, flow_control=flow_control
    )


def parse_light_advertisement(data: bytes) -> LightAdvertisement | None:
    """Parse an Odelic mesh light's manufacturer data (company ID ``0xFFFF``).

    Detects standard broadcast beacons as well as connectable Central-mode
    advertisements (type 0x01 with byte[7] == 0xA1, or type 0x02 with byte[18] == 0xA1).
    """
    for i in range(len(data) - 6):
        if (
            data[i] in (ADV_MARKER.STANDARD, ADV_MARKER.FLOW_CONTROL)
            and data[i + 1] == ADV_MARKER.MAGIC
        ):
            adv_type = data[i + 2]
            if adv_type in (ADV_TYPE.SINGLE, ADV_TYPE.BROADCAST, ADV_TYPE.CONNECTABLE):
                home_id = int.from_bytes(data[i + 3 : i + 7], "little")
                rem = data[i + 7 :]
                root_mac = format_mac_reversed(rem[:6]) if len(rem) >= 6 else None
                is_conn = (
                    adv_type == ADV_TYPE.SINGLE and len(data) - i >= 8 and data[i + 7] == 0xA1
                ) or (
                    adv_type == ADV_TYPE.BROADCAST and len(data) - i >= 19 and data[i + 18] == 0xA1
                )
                return LightAdvertisement(
                    adv_type=adv_type,
                    home_id=home_id,
                    root_mac=root_mac,
                    is_connectable=is_conn,
                )
    return None


# ---------------------------------------------------------------------------
# Handshake Packet Builders & Parsers
# ---------------------------------------------------------------------------


def build_password_response(home_id: int, password: str) -> bytes:
    """Build plaintext ``GET_PASSWORD`` response (10 bytes).

    Format:
        ``02 00 <home_id_4B_LE> <password_4B_ASCII>``
    """
    if len(password) != 4:
        raise ValueError("password must be 4 ASCII characters")
    return (
        bytes([PACKET_TYPE.RESPONSE, CMD_ID.GET_PASSWORD])
        + home_id.to_bytes(4, "little")
        + password.encode("ascii")
    )


def parse_virtual_addr_cmd(data: bytes) -> bytes:
    """Parse ``CMD_ID.GET_VIRTUAL_ADDR`` (``01 0a <vaddr:4>``) -> 4-byte ``own_vAddr``."""
    if len(data) < 6 or data[0] != PACKET_TYPE.CMD or data[1] != CMD_ID.GET_VIRTUAL_ADDR:
        raise ProtocolError(f"Invalid GET_VIRTUAL_ADDR packet: {data.hex()}")
    return bytes(data[2:6])


def parse_mesh_info_cmd(data: bytes) -> MeshInfoEvent:
    """Parse ``CMD_ID.BROADCAST_MESHINFO`` (``01 02 <root_mac:6> <dev_num:2>``)."""
    if len(data) < 10 or data[0] != PACKET_TYPE.CMD or data[1] != CMD_ID.BROADCAST_MESHINFO:
        raise ProtocolError(f"Invalid BROADCAST_MESHINFO packet: {data.hex()}")
    root_mac = format_mac_reversed(data[2:8])
    dev_num = int.from_bytes(data[8:10], "little") or 1
    return MeshInfoEvent(root_mac=root_mac, device_count=dev_num)


# ---------------------------------------------------------------------------
# DATA_EVENT Generic Framing & Control Packet Builders
# ---------------------------------------------------------------------------


def build_data_event(
    destination: bytes,
    channel: int,
    payload: bytes,
) -> bytes:
    """Build raw ``DATA_EVENT`` packet: ``[0x03, dest:4, channel:1, payload...]``."""
    if len(destination) != 4:
        raise ValueError("destination must be 4 bytes")
    return bytes([PACKET_TYPE.DATA_EVENT]) + destination + bytes([channel & 0xFF]) + payload


def build_odelic_event(
    destination: bytes,
    own_vaddr: bytes,
    msg_id: int,
    body: bytes = b"",
    *,
    channel: int = CHANNEL.CONTROL,
) -> bytes:
    """Build an Odelic application ``DATA_EVENT``:
    ``[0x03, dest:4, channel:1, own_vaddr:4, msg_id:1, body...]``.
    """
    if len(own_vaddr) != 4:
        raise ValueError("own_vaddr must be 4 bytes")
    return build_data_event(destination, channel, own_vaddr + bytes([msg_id & 0xFF]) + body)


def parse_data_event(data: bytes) -> DataEventPacket:
    """Parse a ``DATA_EVENT`` packet (``type == 0x03``, len >= 6)."""
    if len(data) < 6:
        raise ProtocolError(f"Packet too short for DATA_EVENT ({len(data)} bytes)")
    if data[0] != PACKET_TYPE.DATA_EVENT:
        raise ProtocolError(f"Not a DATA_EVENT packet (type=0x{data[0]:02X})")
    return DataEventPacket(
        destination=bytes(data[1:5]),
        channel=data[5],
        payload=bytes(data[6:]),
    )


def build_ping_all(own_vaddr: bytes) -> bytes:
    """Build broadcast ping packet (10 bytes): ``03 ffffffff fe <own_vaddr:4>``."""
    if len(own_vaddr) != 4:
        raise ValueError("own_vaddr must be 4 bytes")
    return build_data_event(BROADCAST_ADDRESS, CHANNEL.PING_REQUEST, own_vaddr)


def build_ping_device(vaddr: bytes, own_vaddr: bytes) -> bytes:
    """Build targeted ping packet (10 bytes)."""
    if len(own_vaddr) != 4:
        raise ValueError("own_vaddr must be 4 bytes")
    return build_data_event(vaddr, CHANNEL.PING_REQUEST, own_vaddr)


def build_get_product_id(vaddr: bytes, own_vaddr: bytes) -> bytes:
    """Build product ID query packet (11 bytes): ``03 <vaddr:4> 20 <own_vaddr:4> 02``."""
    return build_odelic_event(vaddr, own_vaddr, MSG_ID.REQUEST_PRODUCT_ID)


def build_get_group_id(own_vaddr: bytes, destination: bytes = BROADCAST_ADDRESS) -> bytes:
    """Build group ID query packet (12 bytes): ``03 ffffffff 20 <own_vaddr:4> d0 01``."""
    return build_odelic_event(destination, own_vaddr, MSG_ID.REQUEST_GROUP_ID, b"\x01")


def build_get_status(own_vaddr: bytes, destination: bytes = BROADCAST_ADDRESS) -> bytes:
    """Build light status query packet (11 bytes)."""
    return build_odelic_event(destination, own_vaddr, MSG_ID.REQUEST_STATUS)


def build_group_assign(light_vaddr: bytes, own_vaddr: bytes, group_id: int) -> bytes:
    """Build ``ASSIGN_GROUP`` (0x30) packet (18 bytes)."""
    if not 0 <= group_id <= 255:
        raise ValueError("group_id must be 0..255")
    body = bytes(6) + bytes([group_id])
    return build_odelic_event(light_vaddr, own_vaddr, MSG_ID.ASSIGN_GROUP, body)


def build_group_remove(light_vaddr: bytes, own_vaddr: bytes, group_id: int) -> bytes:
    """Build ``REMOVE_GROUP`` (0x31) packet (18 bytes)."""
    if not 0 <= group_id <= 255:
        raise ValueError("group_id must be 0..255")
    body = bytes(6) + bytes([group_id])
    return build_odelic_event(light_vaddr, own_vaddr, MSG_ID.REMOVE_GROUP, body)


def build_light_control(
    destination: bytes,
    own_vaddr: bytes,
    color_val: int,
    dim_val: int,
    *,
    lc615_channel: int = 0,
) -> bytes:
    """Build single-light or broadcast ``LIGHT_CONTROL`` (0xC0) packet (18 bytes).

    Uses channel ``0x2A`` when ``destination == BROADCAST_ADDRESS`` (all lights),
    and channel ``0x20`` when targeting a specific light ``vaddr``.
    """
    channel = CHANNEL.BROADCAST_CONTROL if destination == BROADCAST_ADDRESS else CHANNEL.CONTROL
    body = bytes([lc615_channel & 0xFF, color_val & 0xFF, dim_val & 0xFF, 0, 0, 0, 0])
    return build_odelic_event(destination, own_vaddr, MSG_ID.LIGHT_CONTROL, body, channel=channel)


def build_all_power(own_vaddr: bytes, on: bool) -> bytes:
    """Build broadcast All-On / All-Off packet (18 bytes, channel ``0x2A``)."""
    val = POWER_ON_VALUE if on else POWER_OFF_VALUE
    return build_light_control(BROADCAST_ADDRESS, own_vaddr, val, val)


def build_light_power(
    light_vaddr: bytes, own_vaddr: bytes, on: bool, *, lc615_channel: int = 0
) -> bytes:
    """Build single-light On / Off packet (18 bytes)."""
    val = POWER_ON_VALUE if on else POWER_OFF_VALUE
    return build_light_control(light_vaddr, own_vaddr, val, val, lc615_channel=lc615_channel)


def build_light_cct(
    destination: bytes,
    own_vaddr: bytes,
    brightness: int,
    color_temp: int = 50,
    *,
    lc615_channel: int = 0,
) -> bytes:
    """Build single-light (or broadcast) brightness + color temp packet (18 bytes)."""
    if brightness == 0:
        return build_light_power(destination, own_vaddr, False, lc615_channel=lc615_channel)
    color_idx = color_temp_to_index(color_temp)
    dim_idx = brightness_to_dim_index(brightness)
    return build_light_control(
        destination, own_vaddr, color_idx, dim_idx, lc615_channel=lc615_channel
    )


def build_group_control(own_vaddr: bytes, group_id: int, color_val: int, dim_val: int) -> bytes:
    """Build ``GROUP_CONTROL`` (0xC1) packet (20 bytes)."""
    if not 0 <= group_id <= 254:
        raise ValueError("group_id must be 0..254")
    body = bytes([color_val & 0xFF, dim_val & 0xFF, 0, 0, 0, 0, 0, 0, group_id])
    return build_odelic_event(BROADCAST_ADDRESS, own_vaddr, MSG_ID.GROUP_CONTROL, body)


def build_group_power(own_vaddr: bytes, group_id: int, on: bool) -> bytes:
    """Build group On / Off packet (20 bytes)."""
    val = POWER_ON_VALUE if on else POWER_OFF_VALUE
    return build_group_control(own_vaddr, group_id, val, val)


def build_group_cct(
    own_vaddr: bytes, group_id: int, brightness: int, color_temp: int = 50
) -> bytes:
    """Build group brightness + color temp packet (20 bytes)."""
    if brightness == 0:
        return build_group_power(own_vaddr, group_id, False)
    color_idx = color_temp_to_index(color_temp)
    dim_idx = brightness_to_dim_index(brightness)
    return build_group_control(own_vaddr, group_id, color_idx, dim_idx)


def build_light_nightlight(
    destination: bytes, own_vaddr: bytes, level: int = 0, *, is_ceiling: bool = False
) -> bytes:
    """Build single-light nightlight packet (18 bytes).

    - Ceiling lights: ``msg=0xC0, sub=1, 0, level (0..2)``
    - Non-ceiling CCT lights: ``msg=0xC0, sub=0, 0, level+17``
    """
    if not 0 <= level <= 2:
        raise ValueError("nightlight level must be 0, 1, or 2")
    if is_ceiling:
        return build_light_control(destination, own_vaddr, 0, level, lc615_channel=1)
    return build_light_control(destination, own_vaddr, 0, level + 17, lc615_channel=0)


def build_group_nightlight(
    own_vaddr: bytes, group_id: int, level: int = 0, *, is_ceiling: bool = False
) -> bytes:
    """Build group nightlight packet (20 bytes).

    - Ceiling lights: ``MSG_ID.GROUP_NIGHTLIGHT_CEILING (0xC5)`` with ``(0, level)``
    - Common lights: ``MSG_ID.GROUP_CONTROL (0xC1)`` with ``(0, level + 17)``
    """
    if not 0 <= group_id <= 254:
        raise ValueError("group_id must be 0..254")
    if not 0 <= level <= 2:
        raise ValueError("nightlight level must be 0, 1, or 2")
    msg_id = MSG_ID.GROUP_NIGHTLIGHT_CEILING if is_ceiling else MSG_ID.GROUP_CONTROL
    dim_val = level if is_ceiling else level + 17
    body = bytes([0, dim_val, 0, 0, 0, 0, 0, 0, group_id])
    return build_odelic_event(BROADCAST_ADDRESS, own_vaddr, msg_id, body)


def build_light_rgb(light_vaddr: bytes, own_vaddr: bytes, r: int, g: int, b: int) -> bytes:
    """Build single-light RGB color packet (15 bytes)."""
    code = rgb_to_odelic_color_code(r, g, b)
    body = bytes([0, code & 0xFF, (code >> 8) & 0xFF, 6])
    return build_odelic_event(light_vaddr, own_vaddr, MSG_ID.RGB_SINGLE, body)


def build_group_rgb(own_vaddr: bytes, group_id: int, r: int, g: int, b: int) -> bytes:
    """Build group RGB color packet (20 bytes)."""
    if not 0 <= group_id <= 254:
        raise ValueError("group_id must be 0..254")
    code = rgb_to_odelic_color_code(r, g, b)
    body = bytes([code & 0xFF, ((code >> 8) & 0xFF) | 6, 0, 0, 0, 0, 0, 0, group_id])
    return build_odelic_event(BROADCAST_ADDRESS, own_vaddr, MSG_ID.RGB_GROUP, body)


def build_light_rgb_loop(light_vaddr: bytes, own_vaddr: bytes, enabled: bool) -> bytes:
    """Build single-light RGB color loop start/stop packet (13 bytes)."""
    return build_odelic_event(
        light_vaddr, own_vaddr, MSG_ID.RGB_LOOP_SINGLE, bytes([0, 1 if enabled else 0])
    )


def build_group_rgb_loop(own_vaddr: bytes, group_id: int, enabled: bool) -> bytes:
    """Build group RGB color loop start/stop packet (20 bytes)."""
    if not 0 <= group_id <= 254:
        raise ValueError("group_id must be 0..254")
    body = bytes([0, 1 if enabled else 0, 0, 0, 0, 0, 0, 0, group_id])
    return build_odelic_event(BROADCAST_ADDRESS, own_vaddr, MSG_ID.RGB_LOOP_GROUP, body)


def build_scene_save(
    own_vaddr: bytes, scene_id: int, destination: bytes = BROADCAST_ADDRESS
) -> bytes:
    """Build ``SCENE_SAVE`` (0x40) packet (18 bytes)."""
    if not 0 <= scene_id <= 255:
        raise ValueError("scene_id must be 0..255")
    body = bytes(6) + bytes([scene_id])
    return build_odelic_event(destination, own_vaddr, MSG_ID.SCENE_SAVE, body)


def build_scene_recall(
    own_vaddr: bytes, scene_id: int, destination: bytes = BROADCAST_ADDRESS
) -> bytes:
    """Build ``SCENE_RECALL`` (0x42) packet (18 bytes)."""
    if not 0 <= scene_id <= 255:
        raise ValueError("scene_id must be 0..255")
    body = bytes(6) + bytes([scene_id])
    return build_odelic_event(destination, own_vaddr, MSG_ID.SCENE_RECALL, body)


# ---------------------------------------------------------------------------
# Response Parsers
# ---------------------------------------------------------------------------


def parse_ping_response(pkt: DataEventPacket) -> PingResponse:
    """Parse a ping response (channel ``0xFF``, 14-byte payload -> 20-byte PDU).

    Payload layout: ``[mac_rev:6][vaddr:4][ver_product:2][ver_major:1][ver_minor:1]``
    """
    if pkt.channel != CHANNEL.PING_RESPONSE or len(pkt.payload) < 14:
        raise ProtocolError(f"Invalid ping response: ch=0x{pkt.channel:02X} len={len(pkt.payload)}")
    mac = format_mac_reversed(pkt.payload[0:6])
    vaddr = pkt.payload[6:10]
    ver_prod = int.from_bytes(pkt.payload[10:12], "little")
    ver_major = pkt.payload[12]
    ver_minor = pkt.payload[13]
    return PingResponse(
        mac=mac,
        vaddr=vaddr,
        version_product=ver_prod,
        version_major=ver_major,
        version_minor=ver_minor,
    )


def parse_product_id_response(pkt: DataEventPacket) -> ProductIdResponse:
    """Parse ``MSG_ID.PRODUCT_ID_RESPONSE`` (0x80) response.

    Payload layout: ``[vaddr:4][0x80][mac_rev:6][product_id:1][reserved:1][lc615_mode:1]``
    """
    p = pkt.payload
    if len(p) < 12 or p[4] != MSG_ID.PRODUCT_ID_RESPONSE:
        raise ProtocolError(f"Invalid product ID response: {p.hex()}")
    vaddr = p[0:4]
    mac = format_mac_reversed(p[5:11])
    code = p[11]
    lc615_mode = p[13] if len(p) >= 14 else 0
    return ProductIdResponse(vaddr=vaddr, mac=mac, product_code=code, lc615_mode=lc615_mode)


def parse_group_id_response(pkt: DataEventPacket) -> GroupIdResponse:
    """Parse ``MSG_ID.GROUP_ID_RESPONSE`` (0xD7) response.

    Payload layout: ``payload[0:4] = vaddr, payload[4] = 0xD7, payload[12] = group_id``
    """
    p = pkt.payload
    if len(p) < 13 or p[4] != MSG_ID.GROUP_ID_RESPONSE:
        raise ProtocolError(f"Invalid group ID response: {p.hex()}")
    return GroupIdResponse(vaddr=p[0:4], group_id=p[12])


def parse_status_response(pkt: DataEventPacket) -> LightStatusResponse:
    """Parse ``MSG_ID.STATUS_MAIN`` (0x71) or ``STATUS_ALT`` (0x35) response.

    Payload layout:
        payload[0:4] = light vaddr
        payload[4]   = 0x71 or 0x35
        payload[5]   = color_idx (0..20) or 50 (OFF) or 55 (ON)
        payload[6]   = dim_idx (0..19) or 50 (OFF) or 55 (ON)
    """
    p = pkt.payload
    if len(p) < 7 or p[4] not in (MSG_ID.STATUS_MAIN, MSG_ID.STATUS_ALT):
        raise ProtocolError(f"Invalid status response: {p.hex()}")
    vaddr = p[0:4]
    raw_color = p[5]
    raw_dim = p[6]
    if raw_color == POWER_OFF_VALUE and raw_dim == POWER_OFF_VALUE:
        return LightStatusResponse(
            vaddr=vaddr,
            is_on=False,
            brightness=None,
            color_temp=None,
            raw_color=raw_color,
            raw_dim=raw_dim,
        )
    if raw_color == POWER_ON_VALUE and raw_dim == POWER_ON_VALUE:
        return LightStatusResponse(
            vaddr=vaddr,
            is_on=True,
            brightness=None,
            color_temp=None,
            raw_color=raw_color,
            raw_dim=raw_dim,
        )
    return LightStatusResponse(
        vaddr=vaddr,
        is_on=True,
        brightness=dim_index_to_brightness(raw_dim),
        color_temp=index_to_color_temp(raw_color),
        raw_color=raw_color,
        raw_dim=raw_dim,
    )
