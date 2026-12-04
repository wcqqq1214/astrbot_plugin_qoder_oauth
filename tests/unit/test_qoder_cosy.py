"""COSY request signing: envelope shape, signature material and identity blob.

The shape assertions are the ones ``TestCosyHeadersShape`` in CLIProxyAPI's
``codec_test.go`` makes. The two signature vectors were computed independently
with ``openssl md5`` over the five signing fields, so they check the signing
material itself rather than re-running this module's own hash.
"""

from __future__ import annotations

import base64
import hashlib
import json
import unittest

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from src.qoder import cosy
from src.qoder.cosy import QoderUser

USER = QoderUser(
    uid="test-uid",
    token="jt-test",
    machine_id="11111111-2222-4333-8444-555555555555",
    name="tester",
    email="t@t",
)


class SignatureTest(unittest.TestCase):
    def test_matches_independently_computed_vectors(self) -> None:
        # openssl md5 over "<payload>\n<key>\n<ts>\n<body>\n<path>"
        self.assertEqual(
            cosy.compute_signature(
                "payload-b64",
                "key-b64",
                1700000000,
                "body-bytes",
                "/api/v2/model/list",
            ),
            "34804fb9dd00a5802e6a2871fdb79d69",
        )
        self.assertEqual(
            cosy.compute_signature(
                "PAYLOAD",
                "KEY",
                1789964719,
                "ByS..Wj^#SJLNYmYKtDx",
                "/api/v2/service/pro/sse/agent_chat_generation",
            ),
            "add49665b7e440f4d31477480f42657a",
        )

    def test_signature_covers_every_field(self) -> None:
        base = ("payload", "key", 1700000000, "body", "/path")
        signature = cosy.compute_signature(*base)
        for index, changed in enumerate(
            ("payload2", "key2", 1700000001, "body2", "/path2")
        ):
            fields = list(base)
            fields[index] = changed
            self.assertNotEqual(
                cosy.compute_signature(*fields), signature, f"field {index} not signed"
            )

    def test_sig_path_drops_the_algo_prefix_and_the_query(self) -> None:
        self.assertEqual(
            cosy.sig_path(
                "https://api3.qoder.sh/algo/api/v2/service/pro/sse/"
                "agent_chat_generation?FetchKeys=llm_model_result&Encode=1"
            ),
            "/api/v2/service/pro/sse/agent_chat_generation",
        )
        self.assertEqual(
            cosy.sig_path("https://api3.qoder.sh/algo/api/v2/model/list?Encode=1"),
            "/api/v2/model/list",
        )
        self.assertEqual(
            cosy.sig_path("https://openapi.qoder.sh/api/v1/userinfo"),
            "/api/v1/userinfo",
        )


class UserBlobTest(unittest.TestCase):
    def test_blob_decrypts_to_the_identity(self) -> None:
        key = b"0123456789abcdef"
        info, _wrapped = cosy.generate_user_blob(USER, aes_key=key)
        decryptor = Cipher(algorithms.AES(key), modes.CBC(key)).decryptor()
        raw = base64.b64decode(info)
        padded = decryptor.update(raw) + decryptor.finalize()
        pad = padded[-1]
        self.assertEqual(padded[-pad:], bytes([pad]) * pad)
        identity = json.loads(padded[:-pad].decode("utf-8"))
        self.assertEqual(
            identity,
            {
                "uid": "test-uid",
                "aid": "",
                "name": "tester",
                "email": "t@t",
                "security_oauth_token": "jt-test",
            },
        )

    def test_key_is_rsa_wrapped_and_1024_bit(self) -> None:
        _, wrapped = cosy.generate_user_blob(USER)
        self.assertEqual(len(base64.b64decode(wrapped)), 128)

    def test_each_request_gets_a_fresh_key(self) -> None:
        first = cosy.generate_user_blob(USER)
        second = cosy.generate_user_blob(USER)
        self.assertNotEqual(first[1], second[1])
        self.assertNotEqual(first[0], second[0])


class HeadersTest(unittest.TestCase):
    def _headers(self, **kwargs: object) -> dict[str, str]:
        return cosy.build_headers(
            "https://api3.qoder.sh/algo/api/v2/service/pro/sse/agent_chat_generation",
            USER,
            "body",
            1700000000,
            **kwargs,  # type: ignore[arg-type]
        )

    def test_envelope_shape(self) -> None:
        headers = self._headers()
        self.assertTrue(headers["Cosy-Key"])
        self.assertEqual(headers["Cosy-User"], "test-uid")
        authorization = headers["Authorization"]
        self.assertTrue(authorization.startswith("Bearer COSY."))
        self.assertGreaterEqual(len(authorization), 20)
        parts = authorization.split(".")
        self.assertEqual(len(parts), 3)
        base64.b64decode(headers["Cosy-Key"], validate=True)
        base64.b64decode(parts[1], validate=True)
        self.assertEqual(len(parts[2]), 32)
        int(parts[2], 16)

    def test_payload_names_the_envelope_version_and_request(self) -> None:
        headers = self._headers(request_id="fixed-request-id")
        payload = json.loads(base64.b64decode(headers["Authorization"].split(".")[1]))
        self.assertEqual(payload["version"], "v1")
        self.assertEqual(payload["requestId"], "fixed-request-id")
        self.assertEqual(payload["cosyVersion"], "1.1.49")
        self.assertEqual(payload["ideVersion"], "")

    def test_signature_is_over_the_wire_body_and_path(self) -> None:
        url = "https://api3.qoder.sh/algo/api/v2/model/list?Encode=1"
        headers = cosy.build_headers(url, USER, "", 1700000000)
        _, payload, signature = headers["Authorization"].split(".")
        self.assertEqual(
            signature,
            cosy.compute_signature(
                payload, headers["Cosy-Key"], 1700000000, "", "/api/v2/model/list"
            ),
        )

    def test_machine_headers_carry_the_account_machine_id(self) -> None:
        headers = self._headers()
        for header in ("Cosy-ClientIp", "Cosy-MachineId", "Cosy-MachineToken"):
            self.assertEqual(headers[header], USER.machine_id)
        self.assertEqual(headers["Cosy-ClientType"], "10")
        self.assertEqual(headers["Cosy-MachineType"], "5")
        self.assertEqual(headers["Cosy-Version"], "1.1.49")
        self.assertEqual(headers["Cosy-Date"], "1700000000")
        self.assertEqual(headers["Login-Version"], "v2")
        self.assertEqual(headers["Cosy-Data-Policy"], "disagree")
        self.assertEqual(headers["Cosy-Business-Product"], "app")
        self.assertEqual(headers["Cosy-Business-Type"], "agent")

    def test_chat_headers_add_sse_and_model(self) -> None:
        headers = cosy.build_chat_headers(
            "https://api3.qoder.sh/algo/api/v2/service/pro/sse/agent_chat_generation",
            USER,
            "body",
            model_key="qmodel_38max",
            timestamp=1700000000,
        )
        self.assertEqual(headers["Accept"], "text/event-stream")
        self.assertEqual(headers["Cache-Control"], "no-cache")
        self.assertEqual(headers["Accept-Encoding"], "identity")
        self.assertEqual(headers["X-Model-Key"], "qmodel_38max")
        self.assertEqual(headers["X-Model-Source"], "system")
        self.assertTrue(headers["Authorization"].startswith("Bearer COSY."))

    def test_a_signature_needs_uid_token_and_machine_id(self) -> None:
        for field in ("uid", "token", "machine_id"):
            with self.subTest(field=field):
                values = {"uid": "u", "token": "t", "machine_id": "m"}
                values[field] = "  "
                with self.assertRaises(cosy.CosyError):
                    QoderUser(**values)  # type: ignore[arg-type]

    def test_aes_key_must_be_16_bytes(self) -> None:
        with self.assertRaises(cosy.CosyError):
            cosy.aes_encrypt_cbc_base64(b"x", b"short")

    def test_signature_is_md5_hex_of_the_material(self) -> None:
        material = "p\nk\n1\nb\n/p"
        self.assertEqual(
            cosy.compute_signature("p", "k", 1, "b", "/p"),
            hashlib.md5(material.encode("utf-8")).hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()
