"""Unit tests for Odelic BLE mesh packet builders and response parsers."""

import pytest

from custom_components.odelic.odelic_lib.protocol import (
    ADV_TYPE,
    BROADCAST_ADDRESS,
    CHANNEL,
    MSG_ID,
    brightness_to_dim_index,
    build_all_power,
    build_get_group_id,
    build_get_product_id,
    build_get_status,
    build_group_assign,
    build_group_cct,
    build_group_nightlight,
    build_group_power,
    build_group_rgb,
    build_light_cct,
    build_light_power,
    build_light_rgb,
    build_password_response,
    build_phone_advertisement,
    build_ping_all,
    build_scene_recall,
    build_scene_save,
    color_temp_to_index,
    color_temp_to_kelvin,
    dim_index_to_brightness,
    kelvin_to_color_temp,
    parse_data_event,
    parse_group_id_response,
    parse_light_advertisement,
    parse_mesh_info_cmd,
    parse_ping_response,
    parse_product_id_response,
    parse_status_response,
    parse_virtual_addr_cmd,
    rgb_to_odelic_color_code,
)


class TestAdvertisements:
    def test_phone_join_advertisement(self):
        client_id = bytes.fromhex("112233445566")
        adv = build_phone_advertisement(1234, client_id)
        assert adv == bytes([0xC0, 0xFF, 0x05]) + (1234).to_bytes(4, "little") + client_id

    def test_light_broadcast_advertisement(self):
        root_rev = bytes.fromhex("010000ccbbaa")
        mfg = (
            bytes([0xC0, 0xFF, ADV_TYPE.BROADCAST])
            + (1234).to_bytes(4, "little")
            + root_rev
            + bytes(10)
        )
        parsed = parse_light_advertisement(mfg)
        assert parsed is not None
        assert parsed.adv_type == ADV_TYPE.BROADCAST
        assert parsed.home_id == 1234
        assert parsed.root_mac == "AA:BB:CC:00:00:01"
        assert parsed.is_connectable is False


class TestHandshakeAndDiscoveryPackets:
    def test_password_response(self):
        assert build_password_response(1234, "5678") == (
            b"\x02\x00" + (1234).to_bytes(4, "little") + b"5678"
        )

    def test_virtual_addr(self):
        assert parse_virtual_addr_cmd(bytes.fromhex("010a29000000")) == bytes.fromhex("29000000")
        assert parse_virtual_addr_cmd(bytes.fromhex("010a65000000")) == bytes.fromhex("65000000")

    def test_mesh_info(self):
        root_rev = bytes.fromhex("010000ccbbaa")
        info = parse_mesh_info_cmd(b"\x01\x02" + root_rev + (7).to_bytes(2, "little"))
        assert info.root_mac == "AA:BB:CC:00:00:01"
        assert info.device_count == 7

    def test_ping_all(self):
        own = bytes.fromhex("65000000")
        assert build_ping_all(own).hex() == "03fffffffffe65000000"

    def test_ping_responses(self):
        mac1_rev = bytes.fromhex("020000ccbbaa")
        pkt1 = parse_data_event(
            b"\x03\x65\x00\x00\x00\xff"
            + mac1_rev
            + bytes.fromhex("25000000")
            + (40).to_bytes(2, "little")
            + bytes([1, 11])
        )
        p1 = parse_ping_response(pkt1)
        assert p1.mac == "AA:BB:CC:00:00:02"
        assert p1.vaddr.hex() == "25000000"
        assert p1.firmware_version == "40.1.11"
        assert p1.group_new is False

        mac2_rev = bytes.fromhex("030000ccbbaa")
        pkt2 = parse_data_event(
            b"\x03\x65\x00\x00\x00\xff"
            + mac2_rev
            + bytes.fromhex("35000000")
            + (20307).to_bytes(2, "little")
            + bytes([4, 11])
        )
        p2 = parse_ping_response(pkt2)
        assert p2.mac == "AA:BB:CC:00:00:03"
        assert p2.vaddr.hex() == "35000000"
        assert p2.firmware_version == "20307.4.11"
        assert p2.group_new is True

    def test_product_id(self):
        own = bytes.fromhex("65000000")
        assert (
            build_get_product_id(bytes.fromhex("15000000"), own).hex() == "0315000000206500000002"
        )

        mac_rev = bytes.fromhex("020000ccbbaa")
        pkt = parse_data_event(
            b"\x03\x65\x00\x00\x00\x25\x25\x00\x00\x00\x80" + mac_rev + b"\x28\x00\x00"
        )
        prod = parse_product_id_response(pkt)
        assert prod.vaddr.hex() == "25000000"
        assert prod.mac == "AA:BB:CC:00:00:02"
        assert prod.product_code == 0x28

    def test_group_id_and_assign(self):
        own = bytes.fromhex("65000000")
        assert build_get_group_id(own).hex() == "03ffffffff2065000000d001"

        pkt = parse_data_event(bytes.fromhex("03650000002425000000d7110000000000000500"))
        grp = parse_group_id_response(pkt)
        assert grp.vaddr.hex() == "25000000"
        assert grp.group_id == 5

        assign_pkt = build_group_assign(bytes.fromhex("15000000"), own, 2)
        assert assign_pkt.hex() == "031500000020650000003000000000000002"


class TestControlPackets:
    def test_all_power(self):
        own = bytes.fromhex("65000000")
        assert build_all_power(own, False).hex() == "03ffffffff2a65000000c000323200000000"
        assert build_all_power(own, True).hex() == "03ffffffff2a65000000c000373700000000"

    def test_group_cct_brightness(self):
        own = bytes.fromhex("65000000")
        assert build_group_cct(own, 1, brightness=50, color_temp=50).hex() == (
            "03ffffffff2065000000c10a0a00000000000001"
        )
        assert build_group_cct(own, 1, brightness=60, color_temp=60).hex() == (
            "03ffffffff2065000000c10c0800000000000001"
        )
        assert build_group_cct(own, 1, brightness=25, color_temp=25).hex() == (
            "03ffffffff2065000000c1050f00000000000001"
        )

    def test_group_power_and_single_light_control(self):
        own = bytes.fromhex("65000000")
        vaddr = bytes.fromhex("15000000")
        assert build_group_power(own, 1, True).hex() == "03ffffffff2065000000c1373700000000000001"
        assert build_group_power(own, 1, False).hex() == "03ffffffff2065000000c1323200000000000001"
        assert build_light_power(vaddr, own, True).hex() == "03150000002065000000c000373700000000"
        assert build_light_cct(vaddr, own, 100, 100).hex() == "03150000002065000000c000140000000000"
        assert build_light_cct(vaddr, own, 0, 50) == build_light_power(vaddr, own, False)

    def test_nightlight_rgb_scenes_and_status(self):
        own = bytes.fromhex("65000000")
        vaddr = bytes.fromhex("25000000")

        nl_common = build_group_nightlight(own, 1, level=0, is_ceiling=False)
        assert nl_common[10] == MSG_ID.GROUP_CONTROL and nl_common[12] == 17
        nl_ceil = build_group_nightlight(own, 1, level=1, is_ceiling=True)
        assert nl_ceil[10] == MSG_ID.GROUP_NIGHTLIGHT_CEILING and nl_ceil[12] == 1

        assert rgb_to_odelic_color_code(255, 0, 0) == 1786
        assert rgb_to_odelic_color_code(0, 255, 0) == 1824
        assert rgb_to_odelic_color_code(0, 0, 255) == 1862

        grp_rgb = build_group_rgb(own, 1, 255, 0, 0)
        assert len(grp_rgb) == 20
        assert grp_rgb[10] == MSG_ID.RGB_GROUP
        assert grp_rgb[-1] == 1

        single_rgb = build_light_rgb(vaddr, own, 0, 255, 0)
        assert len(single_rgb) == 15
        assert single_rgb[10] == MSG_ID.RGB_SINGLE

        assert build_scene_save(own, 1).hex() == "03ffffffff20650000004000000000000001"
        assert build_scene_recall(own, 1).hex() == "03ffffffff20650000004200000000000001"

        assert build_get_status(own, BROADCAST_ADDRESS).hex() == "03ffffffff206500000070"
        st_off = parse_status_response(
            parse_data_event(
                b"\x03" + own + bytes([CHANNEL.RESPONSE_MAIN]) + vaddr + b"\x71\x32\x32"
            )
        )
        assert st_off.is_on is False
        st_on = parse_status_response(
            parse_data_event(
                b"\x03" + own + bytes([CHANNEL.RESPONSE_MAIN]) + vaddr + b"\x71\x0a\x04"
            )
        )
        assert st_on.is_on is True
        assert st_on.color_temp == 50
        assert st_on.brightness == 80

    def test_conversion_helpers(self):
        assert brightness_to_dim_index(100) == 0
        assert brightness_to_dim_index(50) == 10
        assert brightness_to_dim_index(5) == 19
        assert brightness_to_dim_index(0) == 19
        for pct in range(5, 101, 5):
            assert dim_index_to_brightness(brightness_to_dim_index(pct)) == pct
        assert dim_index_to_brightness(0) == 100
        assert dim_index_to_brightness(19) == 5
        assert color_temp_to_index(0) == 0
        assert color_temp_to_index(100) == 20
        assert kelvin_to_color_temp(2700) == 0
        assert kelvin_to_color_temp(6500) == 100
        assert color_temp_to_kelvin(0) == 2700
        assert color_temp_to_kelvin(100) == 6500

        with pytest.raises(ValueError):
            brightness_to_dim_index(101)
        with pytest.raises(ValueError):
            color_temp_to_index(-1)
