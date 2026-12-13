"""Constants for the Odelic BLE Mesh Home Assistant integration."""

from __future__ import annotations

DOMAIN = "odelic"

CONF_HOME_ID = "home_id"
CONF_PASSWORD = "password"
CONF_ADAPTER = "adapter"
CONF_TRANSPORT = "transport"
CONF_CENTRAL_ADDRESS = "central_address"
CONF_CLIENT_ID = "client_id"
CONF_POLL_INTERVAL = "poll_interval"
CONF_CREATE_INDIVIDUAL_LIGHTS = "create_individual_lights"
CONF_CREATE_GROUPS = "create_groups"

DEFAULT_ADAPTER = "hci0"
DEFAULT_TRANSPORT = "bluez"
DEFAULT_POLL_INTERVAL = 30
DEFAULT_CREATE_INDIVIDUAL_LIGHTS = True
DEFAULT_CREATE_GROUPS = True

TRANSPORT_BLUEZ = "bluez"
TRANSPORT_CENTRAL = "central"

EFFECT_NIGHTLIGHT = "Nightlight"
EFFECT_NIGHTLIGHT_MID = "Nightlight (Medium)"
EFFECT_NIGHTLIGHT_HIGH = "Nightlight (High)"
EFFECT_RGB_LOOP = "RGB Color Loop"

NIGHTLIGHT_EFFECT_LEVELS: dict[str, int] = {
    EFFECT_NIGHTLIGHT: 0,
    EFFECT_NIGHTLIGHT_MID: 1,
    EFFECT_NIGHTLIGHT_HIGH: 2,
}

SERVICE_ASSIGN_GROUP = "assign_group"
SERVICE_SAVE_SCENE = "save_scene"
SERVICE_RECALL_SCENE = "recall_scene"
