"""Unit tests for Odelic BLE mesh cryptography."""

import pytest

from custom_components.odelic.odelic_lib.crypto import OdelicCrypto, pkcs7_pad, pkcs7_unpad
from custom_components.odelic.odelic_lib.exceptions import AuthenticationError


class TestPKCS7:
    def test_pad_and_unpad_various_lengths(self):
        for n in (0, 1, 7, 15, 16, 17, 31, 32):
            raw = bytes(range(n))
            padded = pkcs7_pad(raw, 16)
            assert len(padded) % 16 == 0
            assert len(padded) > n
            assert pkcs7_unpad(padded, 16) == raw

    def test_unpad_invalid(self):
        with pytest.raises(ValueError):
            pkcs7_unpad(b"short")
        with pytest.raises(ValueError):
            pkcs7_unpad(b"\x00" * 16)
        with pytest.raises(ValueError):
            pkcs7_unpad(b"\x01" * 15 + b"\x02")


class TestKeyDerivation:
    def test_interleaved_key_derivation(self):
        # HomeID 1111 = 0x00000457 -> LE [0x57, 0x04, 0x00, 0x00]
        # Password "9999" -> [0x39, 0x39, 0x39, 0x39]
        crypto = OdelicCrypto(1111, "9999")
        expected_prefix = bytes([0x57, 0x39, 0x04, 0x39, 0x00, 0x39, 0x00, 0x39])
        assert crypto.login_key == expected_prefix + b"LOGINKEY"
        assert crypto.event_key == expected_prefix + b"EVENTKEY"
        assert len(crypto.login_key) == 16
        assert len(crypto.event_key) == 16

    def test_invalid_credentials(self):
        crypto = OdelicCrypto()
        with pytest.raises(ValueError):
            crypto.set_credentials(-1, "5678")
        with pytest.raises(ValueError):
            crypto.set_credentials(True, "5678")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            crypto.set_credentials(1234, "567")
        with pytest.raises(ValueError):
            crypto.set_credentials(1234, "56789")
        with pytest.raises(ValueError):
            crypto.set_credentials(1234, "あいうえ")

    def test_operations_without_credentials_raise(self):
        crypto = OdelicCrypto()
        with pytest.raises(RuntimeError):
            crypto.encrypt_login_block(bytes(16))
        with pytest.raises(RuntimeError):
            crypto.encrypt_event(b"abc")
        with pytest.raises(RuntimeError):
            crypto.decrypt_event(bytes(16))


class TestEncryptedSessionCrypto:
    def test_peripheral_login_challenge_response(self):
        crypto = OdelicCrypto(1234, "5678")
        mac = "AA:BB:CC:DD:EE:01"
        nonce = bytes.fromhex("11223344")
        challenge_plain = (1234).to_bytes(4, "little") + nonce + bytes(8)
        challenge_enc = crypto.encrypt_login_block(challenge_plain)

        reply = crypto.handle_peripheral_login_challenge(mac, challenge_enc)
        assert len(reply) == 18
        assert reply[:2] == b"\x02\x19"
        assert crypto.get_device_nonce(mac) == nonce

        dec_reply = crypto.decrypt_login_block(reply[2:])
        assert dec_reply == (1234).to_bytes(4, "little") + b"5678" + nonce + b"\x04\x04\x04\x04"

    def test_peripheral_login_wrong_home_id_fails(self):
        crypto = OdelicCrypto(1234, "5678")
        wrong_plain = (9999).to_bytes(4, "little") + b"\xaa\xbb\xcc\xdd" + bytes(8)
        wrong_enc = crypto.encrypt_login_block(wrong_plain)
        with pytest.raises(AuthenticationError):
            crypto.handle_peripheral_login_challenge("AA:BB:CC:DD:EE:01", wrong_enc)

    def test_central_login_challenge_response(self):
        crypto = OdelicCrypto(1234, "5678")
        mac = "AA:BB:CC:DD:EE:02"
        nonce = bytes.fromhex("deadbeef")
        challenge_plain = (1234).to_bytes(4, "little") + nonce + bytes(8)
        challenge_enc = crypto.encrypt_login_block(challenge_plain)

        cmd = crypto.handle_central_login_challenge(mac, challenge_enc)
        assert len(cmd) == 19
        assert cmd[:3] == b"\x01\x16\x03"
        assert crypto.get_device_nonce(mac) == nonce

        dec_cmd = crypto.decrypt_login_block(cmd[3:])
        assert dec_cmd == (1234).to_bytes(4, "little") + b"5678" + nonce + b"\x04\x04\x04\x04"

    def test_mesh_packet_encrypt_decrypt_roundtrip(self):
        crypto = OdelicCrypto(1234, "5678")
        mac = "AA:BB:CC:DD:EE:02"
        nonce = bytes.fromhex("a1b2c3d4")
        crypto.register_device_nonce(mac, nonce)

        plain = bytes.fromhex("03ffffffff2065000000c10a0a00000000000001")
        wire = crypto.encrypt_mesh_packet(mac, plain)

        assert wire[0] == 0x06
        assert wire[1:6] == plain[1:6]
        assert len(wire) == 6 + 16
        assert wire[6:] != plain[6:]

        recovered = crypto.decrypt_mesh_packet(mac, wire)
        assert recovered == plain

    def test_mesh_packet_exact_block_boundary_adds_full_pad_block(self):
        crypto = OdelicCrypto(1234, "5678")
        mac = "AA:BB:CC:DD:EE:02"
        crypto.register_device_nonce(mac, b"\x01\x02\x03\x04")

        plain = b"\x03\xff\xff\xff\xff\x20" + bytes(range(16))
        wire = crypto.encrypt_mesh_packet(mac, plain)
        assert len(wire) == 6 + 32
        assert crypto.decrypt_mesh_packet(mac, wire) == plain
