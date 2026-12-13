"""Custom exceptions for Odelic BLE mesh communication."""


class OdelicError(Exception):
    """Base exception for all Odelic BLE mesh errors."""


class ScanTimeout(OdelicError):
    """Raised when BLE scanning times out without finding a target device."""


class BLEError(OdelicError):
    """Raised when a BLE transport operation fails."""


class MeshConnectionError(OdelicError):
    """Raised when joining or maintaining a mesh connection fails."""


class AuthenticationError(OdelicError):
    """Raised when mesh authentication fails (e.g., wrong password or Home ID)."""


class ProtocolError(OdelicError):
    """Raised when a malformed or unexpected protocol packet is encountered."""


class UnsupportedTransportError(OdelicError):
    """Raised when the requested BLE transport backend is unavailable."""
