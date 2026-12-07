"""WireGuard keypair generation.

WireGuard private keys are 32 random bytes; public keys are the X25519
scalar-multiplication of the private key. We derive the public key with the
``cryptography`` library so the panel never shells out to ``wg`` (which is not
installed on the Windows control machine).
"""
from __future__ import annotations

import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey


def generate_wg_keypair() -> tuple[str, str]:
    """Return ``(private_key, public_key)`` as WireGuard base64 strings."""
    private = X25519PrivateKey.generate()
    private_raw = private.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    public_raw = private.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    private_b64 = base64.b64encode(private_raw).decode("ascii")
    public_b64 = base64.b64encode(public_raw).decode("ascii")
    return private_b64, public_b64
