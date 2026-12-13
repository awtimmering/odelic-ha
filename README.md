# Odelic BLE Mesh for Home Assistant

[![Validate](https://github.com/awtimmering/odelic-ha/actions/workflows/validate.yml/badge.svg)](https://github.com/awtimmering/odelic-ha/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Local Bluetooth LE (BLE) Mesh integration for **Odelic (オーデリック) Connected Lighting** fixtures in Home Assistant. No cloud account, dedicated tablet, or extra bridge hardware required.

> **Unofficial integration:** This is an independent, community-maintained project and
> is not affiliated with, endorsed by, or supported by Odelic Co., Ltd.

---

## Background

When we refurbished our newly acquired apartment in 2020, I was keen on having digitally
controllable lights. Whereas Philips Hue would have been the default choice, our
(otherwise fantastic) designer convinced us to go for Odelic, which has smaller lights
that fit better in the interior.

Long story short: the lights look great, but unfortunately the software and underlying
protocol do not live up to them. The official Odelic [CONNECTED LIGHTING app](https://play.google.com/store/apps/details?id=jp.co.odelic.smt.remote10&hl=ja)
has a 1.3★ rating on Google Play.

Over the years I've made some limited attempts (with only small successes) to create
a Python interface to the Odelic lights over BLE, so that I could integrate the lights
into my [Home Assistant](https://www.home-assistant.io/) rules & triggers. In November
2026, Gemini Neon finally helped make this a reality. I am now able to control the lights
and color temperature, and have them synced to, e.g., the daily sunrise & sunset cycle.

This repo represents the Neon implementation, which works for me but is otherwise
untried. It requires you to know your Home ID & Password, instructions for which you
can find below. PRs are welcome if you find minor tweaks are needed for your setup —
otherwise, I'm sure your agents can tune it locally to your liking.

---

## Features

* **100% local BLE mesh control** (`local_polling` with live connection events and configurable status polling to track manual changes from physical remotes and wall switches).
* **Automatic discovery** of Odelic light groups and individual fixtures — your Home Assistant host only needs to be in Bluetooth range of **one** powered light, which bridges the rest of the mesh.
* **Full lighting control:**
  * Power on / off (per group or per fixture)
  * Brightness (5–100%)
  * Tunable white color temperature (`2700K–6500K`) — changing Kelvin on a group preserves current brightness
  * RGB color & RGB Color Loop effect (on RGB-capable fixtures)
  * Built-in **Nightlight** effects (`Nightlight`, `Nightlight (Medium)`, `Nightlight (High)`)
* **Wall-switch resilience:** Gracefully handles overnight wall-switch power cuts and automatically reconnects and rediscovers lights when power returns.
* **Diagnostic & management helpers:**
  * **Identify** buttons to blink individual lights or groups
  * **Refresh Mesh** button to force rediscovery
  * Services: `odelic.assign_group`, `odelic.save_scene`, `odelic.recall_scene`
* **English & Japanese UI translations.**

---

## Requirements & Hardware Notes

> **Important: Local Linux Bluetooth adapter required for standard lights.**
>
> Most Odelic Connected Lighting fixtures expect the controller to act as a **BLE Peripheral** (GATT server + LE advertisement) so a nearby light connects *to* your Home Assistant host.
>
> * **Supported:** Home Assistant OS / Supervised / Container on **Linux** (e.g. Raspberry Pi 4/5, Intel NUC, mini-PC) with an onboard or USB Bluetooth adapter accessible via BlueZ (`hci0`).
> * **Not supported for standard Peripheral-mode lights:** ESPHome Bluetooth Proxies (they only support BLE Central/scanning, not Peripheral GATT server mode).
> * **Connectable lights / BLE dongles *(experimental)*:** Can use the optional **Bleak Central** transport by specifying the target MAC address.

---

## Finding Your Home ID & Password

You need two values to connect to your Odelic mesh: a numeric **Home ID** and a **4-character Password**.

1. Open the official **CONNECTED LIGHTING** app (used to pair your lights or remote).
2. Open the app's **Menu / Settings** screen and locate your **8-character mesh ID** (for example, `ID: 12345678`).
   * The **first 4 digits** (`1234`) are your **Home ID**.
   * The **last 4 characters** (`5678`) are your **Password**.
3. Close the CONNECTED LIGHTING app before connecting from Home Assistant (only one controller should hold the active BLE mesh bridge session at a time).

---

## Installation

### Home Assistant Marketplace / HACS (Recommended)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=awtimmering&repository=odelic-ha&category=integration)

1. Open **Settings → Marketplace** (or **HACS**) in Home Assistant.
2. Search for **Odelic BLE Mesh** (or add `https://github.com/awtimmering/odelic-ha` as a custom repository under category **Integration**).
3. Download **Odelic BLE Mesh** and restart Home Assistant.

### Manual Installation

Copy `custom_components/odelic` into your Home Assistant `/config/custom_components/` directory and restart Home Assistant.

---

## Configuration

1. Go to **Settings → Devices & Services → Add Integration → Odelic BLE Mesh**.
2. Enter:
   * **Home ID** — numeric mesh ID (e.g. `1234`)
   * **Password** — 4-character ASCII password (e.g. `5678`)
   * **Bluetooth adapter** — usually `hci0`
   * **BLE transport** — keep **BlueZ Peripheral** for standard lights (or choose **Bleak Central** + target MAC for connectable lights/dongles)
   * **Status poll interval** — default `30` seconds (detects changes made with physical remotes or wall switches)
3. Home Assistant creates light and identify-button entities for each discovered group (for example `light.group_1`, `light.group_2`) and fixture. You can toggle whether to create group entities and/or individual fixture entities later under **Configure** (options flow).

---

## Services

| Service | Description |
| --- | --- |
| `odelic.assign_group` | Assign a light (by full MAC address or virtual address) to group `0–254` (or `255` to ungroup), with optional read-back verification. |
| `odelic.save_scene` | Save the current lighting state to an Odelic built-in scene slot (`0–255`), globally or for a single light. |
| `odelic.recall_scene` | Recall a saved Odelic built-in scene slot (`0–255`), globally or for a single light. |

---

## Example Automations

Ready-to-use YAML examples are included in the [`examples/`](examples/) directory (replace `light.group_1` / `light.group_2` with your own group entity IDs):

* [`examples/circadian_color_temp.yaml`](examples/circadian_color_temp.yaml) — Automatically shift color temperature between warm (`2700K`) in the evening and neutral (`3840K`) during the day, both on schedule and whenever a light is switched on manually.
* [`examples/nightlight_bedtime.yaml`](examples/nightlight_bedtime.yaml) — Switch bedroom lights to Odelic's built-in `Nightlight` effect at bedtime and turn them off after a delay.
* [`examples/scene_and_presence.yaml`](examples/scene_and_presence.yaml) — Recall a saved hardware scene when arriving home after dark, and turn off all Odelic groups when everyone leaves.

### Quick Example: Circadian Color Temperature

```yaml
alias: Odelic Circadian Color Temp (2700K Evening / 3840K Day)
mode: parallel
triggers:
  - trigger: state
    id: light_on
    entity_id:
      - light.group_1
      - light.group_2
    to: "on"
  - trigger: time
    id: schedule
    at: "07:00:00"
  - trigger: time
    id: schedule
    at: "19:00:00"
actions:
  - variables:
      kelvin: "{{ 3840 if 7 <= now().hour < 19 else 2700 }}"
      targets: >
        {% if trigger.id == 'light_on' %}
          {{ [trigger.entity_id] }}
        {% else %}
          {{ ['light.group_1', 'light.group_2'] | select('is_state', 'on') | list }}
        {% endif %}
  - if:
      - condition: template
        value_template: "{{ targets | length > 0 }}"
    then:
      - action: light.turn_on
        target:
          entity_id: "{{ targets }}"
        data:
          color_temp_kelvin: "{{ kelvin }}"
```

---

## Troubleshooting

* **Lights show as unavailable or no entities appear after adding the integration:**
  * The config flow saves credentials without blocking on a live BLE handshake; once added, the integration advertises in the background until a light connects.
  * Make sure at least one Odelic light is powered on at the wall switch and within Bluetooth range of your Home Assistant host.
  * Close the official CONNECTED LIGHTING app so it is not holding the active mesh connection.
  * Verify your Linux host's Bluetooth adapter is powered on (`bluetoothctl show`).
* **Lights were powered off at the wall switch when Home Assistant started:**
  * This is normal. The integration stays loaded and advertises in the background; as soon as any light regains wall power, it connects and rediscovers automatically.
* **Docker / Container installs:**
  * Mount the host D-Bus socket (`/run/dbus:/run/dbus:ro`) and ensure the container has access to the BlueZ system bus.

---

## 日本語概要 (Japanese Overview)

**オーデリック（ODELIC）CONNECTED LIGHTING** 対応の Bluetooth（BLE メッシュ）照明を、Home Assistant からローカルで直接制御するための非公式カスタムインテグレーションです。専用タブレットやクラウドは不要です。

* **主な機能:** グループ・個別照明の ON/OFF、調光（5〜100%）、調色（2700K〜6500K）、常夜灯（Nightlight）、RGB 制御、シーン保存・呼び出し、物理スイッチ切断後の自動再接続。
* **動作環境:** Bluetooth アダプター（`hci0` 等）を備えた Linux 環境（Raspberry Pi / HAOS 等）が必要です。※標準の BLE ペリフェラル接続では ESPHome Bluetooth Proxy は利用できません。
* **Home ID とパスワードの確認方法:** 公式 **CONNECTED LIGHTING** アプリのメニュー画面に表示される8文字の ID（例: `12345678`）の前半4桁（`1234`）が **Home ID**、末尾4文字（`5678`）が **パスワード** です。Home Assistant から接続する際は、公式アプリを閉じてください。

---

## Credits

Developed with **Gemini Neon**.

---

## License

MIT — see [LICENSE](LICENSE).
