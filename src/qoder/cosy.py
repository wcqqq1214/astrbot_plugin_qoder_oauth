"""COSY request signing for Qoder's ``/algo`` endpoints.

Qoder's gateway does not accept a bare bearer token on the agent endpoints.
Every request carries ``Authorization: Bearer COSY.<payload>.<signature>``
whose payload encrypts the caller's identity, plus a header set that declares
a Qoder client.

The construction, in order (ported from CLIProxyAPI
``internal/auth/qoder/cosy.go``):

1. a random 16-character AES key;
2. the user info (``uid``, ``aid``, ``name``, ``email``,
   ``security_oauth_token``) as JSON, AES-128-CBC encrypted with that key
   used as both key and IV;
3. the AES key itself RSA-encrypted (PKCS#1 v1.5) with Qoder's published
   public key — that ciphertext is ``Cosy-Key``;
4. a payload ``{version, requestId, info, cosyVersion, ideVersion}``,
   Base64'd;
5. ``sig = MD5(payload + "\\n" + cosyKey + "\\n" + timestamp + "\\n" + body +
   "\\n" + path)``, where ``path`` is the URL path with the ``/algo`` prefix
   removed and ``body`` is the *encoded* body actually sent on the wire.

Because the body is signed, a signature is only valid for the exact bytes on
the wire: re-encoding a body (a retry, a new request id) requires re-signing.

One deliberate difference from the Go original: the machine identity headers
carry the account's fixed ``machine_id`` rather than a fresh UUID per request,
so that an account keeps one device identity across requests.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .constants import (
    BUSINESS_PRODUCT,
    BUSINESS_TYPE,
    CLIENT_TYPE,
    COSY_VERSION,
    DATA_POLICY,
    LOGIN_VERSION,
    MACHINE_OS,
    MACHINE_TYPE,
    RSA_PUBLIC_KEY_PEM,
    SCENE,
)


class CosyError(ValueError):
    """The COSY envelope cannot be built for this caller."""


@dataclass(frozen=True)
class QoderUser:
    """The identity a signature is built for.

    ``uid`` must be the account's real user id: the gateway answers
    ``105 Login expired`` when the payload carries a placeholder.
    """

    uid: str
    token: str
    machine_id: str
    name: str = ""
    email: str = ""

    def __post_init__(self) -> None:
        if not self.uid.strip():
            raise CosyError("a Qoder signature needs the account's uid")
        if not self.token.strip():
            raise CosyError("a Qoder signature needs the account's job token")
        if not self.machine_id.strip():
            raise CosyError("a Qoder signature needs the account's machine id")


def _public_key() -> Any:
    return serialization.load_pem_public_key(RSA_PUBLIC_KEY_PEM.encode("ascii"))


def aes_encrypt_cbc_base64(plaintext: bytes, key: bytes) -> str:
    """AES-128-CBC with ``key`` reused as the IV, PKCS#7 padded, Base64'd."""
    if len(key) != 16:
        raise CosyError("the AES key must be 16 bytes")
    pad = 16 - (len(plaintext) % 16)
    padded = plaintext + bytes([pad]) * pad
    encryptor = Cipher(algorithms.AES(key), modes.CBC(key)).encryptor()
    return base64.b64encode(encryptor.update(padded) + encryptor.finalize()).decode(
        "ascii"
    )


def rsa_encrypt_base64(data: bytes) -> str:
    """RSA/ECB/PKCS1Padding with Qoder's published key, Base64'd."""
    encrypted = _public_key().encrypt(data, padding.PKCS1v15())
    return base64.b64encode(encrypted).decode("ascii")


def generate_user_blob(
    user: QoderUser, *, aes_key: bytes | None = None
) -> tuple[str, str]:
    """The AES-encrypted identity and its RSA-wrapped key, both Base64'd.

    Returns ``(info, key)``. ``aes_key`` is injectable so tests can pin the
    ciphertext; production callers leave it unset and get a fresh random key.
    """
    raw = json.dumps(
        {
            "uid": user.uid,
            "aid": "",
            "name": user.name,
            "email": user.email,
            "security_oauth_token": user.token,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    key = aes_key if aes_key is not None else uuid.uuid4().hex[:16].encode("ascii")
    return aes_encrypt_cbc_base64(raw, key), rsa_encrypt_base64(key)


def sig_path(url: str) -> str:
    """The signed path: the URL path without the gateway's ``/algo`` prefix."""
    path = urlsplit(url).path
    path = path.removeprefix("/algo")
    return path


def compute_signature(
    payload: str, cosy_key: str, timestamp: int, body: str, path: str
) -> str:
    """The MD5 hex signature over the envelope's five signing fields."""
    material = f"{payload}\n{cosy_key}\n{timestamp}\n{body}\n{path}"
    return hashlib.md5(material.encode("utf-8")).hexdigest()


def build_headers(
    url: str,
    user: QoderUser,
    body: str,
    timestamp: int | None = None,
    *,
    aes_key: bytes | None = None,
    request_id: str | None = None,
) -> dict[str, str]:
    """The full COSY header set for a request to ``url`` whose wire body is ``body``.

    ``body`` must be the body as it goes on the wire (already encoded), because
    that is what the signature covers.
    """
    ts = int(time.time()) if timestamp is None else int(timestamp)
    info, key = generate_user_blob(user, aes_key=aes_key)
    request = request_id if request_id is not None else uuid.uuid4().hex
    payload = base64.b64encode(
        json.dumps(
            {
                "version": "v1",
                "requestId": request,
                "info": info,
                "cosyVersion": COSY_VERSION,
                "ideVersion": "",
            },
            separators=(",", ":"),
        ).encode("utf-8")
    ).decode("ascii")
    signature = compute_signature(payload, key, ts, body, sig_path(url))
    machine = user.machine_id
    return {
        "Accept": "application/json",
        "Accept-Encoding": "identity",
        "Content-Type": "application/json",
        "Authorization": f"Bearer COSY.{payload}.{signature}",
        "Cosy-Business-Product": BUSINESS_PRODUCT,
        "Cosy-Business-Type": BUSINESS_TYPE,
        "Cosy-ClientIp": machine,
        "Cosy-ClientType": CLIENT_TYPE,
        "Cosy-Data-Policy": DATA_POLICY,
        "Cosy-Date": str(ts),
        "Cosy-Key": key,
        "Cosy-MachineId": machine,
        "Cosy-MachineToken": machine,
        "Cosy-MachineType": MACHINE_TYPE,
        "Cosy-MachineOS": MACHINE_OS,
        "Cosy-Scene": SCENE,
        "Cosy-User": user.uid,
        "Cosy-Version": COSY_VERSION,
        "Login-Version": LOGIN_VERSION,
    }


def build_chat_headers(
    url: str,
    user: QoderUser,
    body: str,
    *,
    model_key: str,
    model_source: str = "system",
    timestamp: int | None = None,
    aes_key: bytes | None = None,
    request_id: str | None = None,
) -> dict[str, str]:
    """The COSY headers of a chat call, with the SSE and model headers added."""
    headers = build_headers(
        url,
        user,
        body,
        timestamp,
        aes_key=aes_key,
        request_id=request_id,
    )
    headers.update(
        {
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "Accept-Encoding": "identity",
            "X-Model-Key": model_key,
            "X-Model-Source": model_source,
        }
    )
    return headers
