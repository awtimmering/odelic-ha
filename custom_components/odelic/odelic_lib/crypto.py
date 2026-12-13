"""Cryptography helpers for Odelic BLE mesh communication.

Implements key derivation, AES-128-ECB challenge-response authentication,
and nonce-masked packet encryption for encrypted mesh peers.
"""

from __future__ import annotations

from Crypto.Cipher import AES

from .exceptions import AuthenticationError


def pkcs7_pad(data: bytes, block_size: int = 16) -> bytes:
    """Apply PKCS#7 padding (always adds 1..block_size bytes)."""
    pad_len = block_size - (len(data) % block_size)
    return data + bytes([pad_len] * pad_len)


def pkcs7_unpad(data: bytes, block_size: int = 16) -> bytes:
    """Remove and validate PKCS#7 padding."""
    if not data or len(data) % block_size != 0:
        raise ValueError("Padded data length must be a non-zero multiple of block size")
    pad_len = data[-1]
    if pad_len < 1 or pad_len > block_size:
        raise ValueError(f"Invalid PKCS#7 padding length: {pad_len}")
    if data[-pad_len:] != bytes([pad_len] * pad_len):
        raise ValueError("Invalid PKCS#7 padding bytes")
    return data[:-pad_len]


def _normalize_mac(mac: str | bytes) -> bytes:
    """Normalize a 6-byte MAC address from string ('AA:BB:...') or raw bytes."""
    if isinstance(mac, bytes):
        if len(mac) != 6:
            raise ValueError("MAC bytes must be 6 bytes")
        return mac
    cleaned = mac.replace(":", "").replace("-", "").replace(" ", "").upper()
    if len(cleaned) != 12:
        raise ValueError(f"Invalid MAC address: {mac!r}")
    return bytes.fromhex(cleaned)


def _xor_repeating(data: bytes, key4: bytes) -> bytes:
    """XOR ``data`` with a repeating 4-byte session nonce."""
    if len(key4) != 4:
        raise ValueError("Session nonce must be 4 bytes")
    return bytes(b ^ key4[i & 3] for i, b in enumerate(data))


class OdelicCrypto:
    """Handles AES-128 session cryptography for encrypted Odelic BLE mesh peers."""

    LOGIN_KEY_SUFFIX = b"LOGINKEY"
    EVENT_KEY_SUFFIX = b"EVENTKEY"

    def __init__(self, home_id: int | None = None, password: str | None = None) -> None:
        self._home_id: int | None = None
        self._password: str | None = None
        self._home_id_bytes: bytes | None = None
        self._password_bytes: bytes | None = None
        self._login_key: bytes | None = None
        self._event_key: bytes | None = None
        self._device_nonces: dict[bytes, bytes] = {}

        if home_id is not None and password is not None:
            self.set_credentials(home_id, password)

    def set_credentials(self, home_id: int, password: str) -> None:
        """Set mesh credentials and derive interleaved AES-128 login/event keys.

        Key layout:
            key[0:8]  = [h0, p0, h1, p1, h2, p2, h3, p3]
            login_key = key[0:8] + b"LOGINKEY"
            event_key = key[0:8] + b"EVENTKEY"
        """
        if (
            not isinstance(home_id, int)
            or isinstance(home_id, bool)
            or not (0 <= home_id <= 0xFFFFFFFF)
        ):
            raise ValueError("home_id must be a non-negative 32-bit integer")

        if not isinstance(password, str) or len(password) != 4:
            raise ValueError("password must be a 4-character string")

        try:
            password_bytes = password.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ValueError("password must contain only ASCII characters") from exc

        self._home_id = home_id
        self._password = password
        self._home_id_bytes = home_id.to_bytes(4, "little")
        self._password_bytes = password_bytes

        interleaved = bytes(
            [
                self._home_id_bytes[0],
                self._password_bytes[0],
                self._home_id_bytes[1],
                self._password_bytes[1],
                self._home_id_bytes[2],
                self._password_bytes[2],
                self._home_id_bytes[3],
                self._password_bytes[3],
            ]
        )
        self._login_key = interleaved + self.LOGIN_KEY_SUFFIX
        self._event_key = interleaved + self.EVENT_KEY_SUFFIX
        self._device_nonces.clear()

    @property
    def home_id(self) -> int | None:
        return self._home_id

    @property
    def password(self) -> str | None:
        return self._password

    @property
    def home_id_bytes(self) -> bytes:
        if self._home_id_bytes is None:
            raise RuntimeError("Credentials not set")
        return self._home_id_bytes

    @property
    def password_bytes(self) -> bytes:
        if self._password_bytes is None:
            raise RuntimeError("Credentials not set")
        return self._password_bytes

    @property
    def login_key(self) -> bytes | None:
        return self._login_key

    @property
    def event_key(self) -> bytes | None:
        return self._event_key

    def register_device_nonce(self, mac: str | bytes, nonce: bytes) -> None:
        """Register the 4-byte session nonce for an encrypted peer MAC."""
        if len(nonce) != 4:
            raise ValueError("Session nonce must be 4 bytes")
        self._device_nonces[_normalize_mac(mac)] = nonce

    def get_device_nonce(self, mac: str | bytes) -> bytes | None:
        """Retrieve the 4-byte session nonce for a peer MAC, if any."""
        return self._device_nonces.get(_normalize_mac(mac))

    def remove_device(self, mac: str | bytes) -> None:
        """Forget session state for a disconnected device."""
        self._device_nonces.pop(_normalize_mac(mac), None)

    def reset_sessions(self) -> None:
        """Clear all per-device nonces."""
        self._device_nonces.clear()

    # ------------------------------------------------------------------
    # AES-128-ECB Login & Event primitives
    # ------------------------------------------------------------------

    def encrypt_login_block(self, block16: bytes) -> bytes:
        """Encrypt a single 16-byte login block with ``LOGINKEY``."""
        if self._login_key is None:
            raise RuntimeError("Credentials not set")
        if len(block16) != 16:
            raise ValueError("Login block must be exactly 16 bytes")
        return AES.new(self._login_key, AES.MODE_ECB).encrypt(block16)

    def decrypt_login_block(self, block16: bytes) -> bytes:
        """Decrypt a single 16-byte login block with ``LOGINKEY``."""
        if self._login_key is None:
            raise RuntimeError("Credentials not set")
        if len(block16) != 16:
            raise ValueError("Login block must be exactly 16 bytes")
        return AES.new(self._login_key, AES.MODE_ECB).decrypt(block16)

    def encrypt_event(self, data: bytes) -> bytes:
        """Encrypt arbitrary bytes with ``EVENTKEY`` using AES-128-ECB + PKCS#7 padding."""
        if self._event_key is None:
            raise RuntimeError("Credentials not set")
        padded = pkcs7_pad(data, 16)
        return AES.new(self._event_key, AES.MODE_ECB).encrypt(padded)

    def decrypt_event(self, data: bytes) -> bytes:
        """Decrypt AES-128-ECB data with ``EVENTKEY`` and remove PKCS#7 padding."""
        if self._event_key is None:
            raise RuntimeError("Credentials not set")
        if not data or len(data) % 16 != 0:
            raise ValueError("Encrypted data length must be a non-zero multiple of 16")
        raw = AES.new(self._event_key, AES.MODE_ECB).decrypt(data)
        return pkcs7_unpad(raw, 16)

    # ------------------------------------------------------------------
    # Encrypted login challenge-response
    # ------------------------------------------------------------------

    def handle_peripheral_login_challenge(self, mac: str | bytes, challenge16: bytes) -> bytes:
        """Process an encrypted peripheral login challenge (``[0x01, 0x19, <16B>]``)."""
        if len(challenge16) != 16:
            raise AuthenticationError("Peripheral login challenge must be 16 bytes")
        dec = self.decrypt_login_block(challenge16)
        if dec[:4] != self.home_id_bytes:
            raise AuthenticationError("Home ID mismatch in peripheral login challenge")
        nonce = dec[4:8]
        self.register_device_nonce(mac, nonce)
        reply_plain = self.home_id_bytes + self.password_bytes + nonce + b"\x04\x04\x04\x04"
        reply_enc = self.encrypt_login_block(reply_plain)
        return b"\x02\x19" + reply_enc

    def handle_central_login_challenge(self, mac: str | bytes, challenge16: bytes) -> bytes:
        """Process a Central-mode login challenge (``[0x02, 0x20, <16B>]``)."""
        if len(challenge16) != 16:
            raise AuthenticationError("Central login challenge must be 16 bytes")
        dec = self.decrypt_login_block(challenge16)
        if dec[:4] != self.home_id_bytes:
            raise AuthenticationError("Home ID mismatch in central login challenge")
        nonce = dec[4:8]
        self.register_device_nonce(mac, nonce)
        reply_plain = self.home_id_bytes + self.password_bytes + nonce + b"\x04\x04\x04\x04"
        reply_enc = self.encrypt_login_block(reply_plain)
        return b"\x01\x16\x03" + reply_enc

    # ------------------------------------------------------------------
    # Encrypted DATA_EVENT framing
    # ------------------------------------------------------------------

    def encrypt_mesh_packet(self, mac: str | bytes, data_event: bytes) -> bytes:
        """Encrypt a plaintext ``DATA_EVENT`` (type ``0x03``) into wire type ``0x06``."""
        if len(data_event) < 7 or data_event[0] != 0x03:
            raise ValueError("encrypt_mesh_packet requires a DATA_EVENT (0x03) of >= 7 bytes")
        nonce = self.get_device_nonce(mac)
        if nonce is None:
            raise RuntimeError(f"No session nonce registered for device {mac!r}")

        header = b"\x06" + data_event[1:6]
        ciphertext = self.encrypt_event(data_event[6:])
        masked = _xor_repeating(ciphertext, nonce)
        return header + masked

    def decrypt_mesh_packet(self, mac: str | bytes, packet: bytes) -> bytes:
        """Decrypt a wire type ``0x06`` encrypted packet back into ``DATA_EVENT`` (``0x03``)."""
        if len(packet) < 22 or packet[0] != 0x06:
            raise ValueError("decrypt_mesh_packet requires a type 0x06 packet of >= 22 bytes")
        nonce = self.get_device_nonce(mac)
        if nonce is None:
            raise RuntimeError(f"No session nonce registered for device {mac!r}")

        unmasked = _xor_repeating(packet[6:], nonce)
        plaintext = self.decrypt_event(unmasked)
        return b"\x03" + packet[1:6] + plaintext
