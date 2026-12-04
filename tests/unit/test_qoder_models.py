"""Qoder's model catalogue, checked against CLIProxyAPI's ``models_test.go``."""

from __future__ import annotations

import json
import unittest
from collections.abc import Callable
from typing import Any

import httpx

from src.qoder import models
from src.qoder.cosy import QoderUser
from src.qoder.errors import QoderError, QoderPlanError

USER = QoderUser(uid="u-1", token="jt-1", machine_id="m-1")

LISTING = """{"chat":[
    {"key":"auto","display_name":"Auto","enable":true,"max_input_tokens":200000},
    {"key":"qfmodel","display_name":"Qwen3.8-Flash","enable":true,"is_vl":true,"max_input_tokens":180000},
    {"key":"qmodel_38max","display_name":"Qwen3.8-Max","enable":true,"max_input_tokens":180000,"is_reasoning":true},
    {"key":"ultimate","display_name":"Ultimate","enable":false,"max_input_tokens":1000000}
],"assistant":[]}"""


class ParseModelsTest(unittest.TestCase):
    def test_keeps_enabled_routable_chat_models(self) -> None:
        parsed = models.parse_models(LISTING)
        self.assertEqual([model.key for model in parsed], ["qfmodel", "qmodel_38max"])
        self.assertEqual(parsed[0].id, "qoder/qfmodel")
        self.assertTrue(parsed[0].is_vl)
        self.assertEqual(parsed[0].display_name, "Qwen3.8-Flash")
        self.assertEqual(parsed[0].name, "Qwen3.8-Flash")
        self.assertEqual(parsed[0].max_input_tokens, 180000)
        self.assertTrue(parsed[1].is_reasoning)

    def test_an_empty_listing_has_no_models(self) -> None:
        self.assertEqual(models.parse_models("{}"), [])
        self.assertEqual(models.parse_models('{"chat":[]}'), [])

    def test_invalid_json_is_an_error(self) -> None:
        with self.assertRaises(QoderError):
            models.parse_models("not json")

    def test_a_decoded_listing_is_accepted(self) -> None:
        parsed = models.parse_models(json.loads(LISTING))
        self.assertEqual(len(parsed), 2)

    def test_max_output_tokens_comes_from_the_context_config(self) -> None:
        parsed = models.parse_models(
            {
                "chat": [
                    {
                        "key": "qfmodel",
                        "enable": True,
                        "context_config": {"max_output_tokens": 65536},
                    }
                ]
            }
        )
        self.assertEqual(parsed[0].max_output_tokens, 65536)

    def test_routability(self) -> None:
        self.assertFalse(models.is_routable_model(""))
        self.assertFalse(models.is_routable_model("  "))
        self.assertFalse(models.is_routable_model("auto"))
        self.assertFalse(models.is_routable_model("default"))
        self.assertTrue(models.is_routable_model("qfmodel"))

    def test_id_format(self) -> None:
        self.assertEqual(models.ModelInfo(key="  qfmodel  ").id, "qoder/qfmodel")

    def test_price_factor_text(self) -> None:
        self.assertEqual(models.format_price_factor_credits(0), "x0.00 credits")
        self.assertEqual(models.format_price_factor_credits(0.5), "x0.50 credits")

    def test_url(self) -> None:
        url = models.build_models_url("https://api3.qoder.sh")
        self.assertTrue(url.startswith("https://api3.qoder.sh"))
        self.assertTrue(url.endswith("/algo/api/v2/model/list?Encode=1"))
        self.assertEqual(
            models.build_models_url("https://api3.qoder.sh/"),
            "https://api3.qoder.sh/algo/api/v2/model/list?Encode=1",
        )


class FetchModelsTest(unittest.IsolatedAsyncioTestCase):
    async def _fetch(self, handler: Callable[[httpx.Request], httpx.Response]) -> Any:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await models.fetch_models(client, USER)

    async def test_the_request_is_signed_and_the_answer_parsed(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["method"] = request.method
            seen["authorization"] = request.headers.get("authorization")
            seen["cosy_user"] = request.headers.get("cosy-user")
            seen["cosy_key"] = request.headers.get("cosy-key")
            return httpx.Response(200, text=LISTING)

        parsed = await self._fetch(handler)
        self.assertEqual(seen["method"], "GET")
        self.assertIn("/algo/api/v2/model/list", seen["url"])
        self.assertTrue(seen["authorization"].startswith("Bearer COSY."))
        self.assertEqual(seen["cosy_user"], "u-1")
        self.assertTrue(seen["cosy_key"])
        self.assertEqual([model.key for model in parsed], ["qfmodel", "qmodel_38max"])

    async def test_a_refusal_is_raised_by_status(self) -> None:
        with self.assertRaises(QoderPlanError):
            await self._fetch(lambda request: httpx.Response(403, text="{}"))
        with self.assertRaises(QoderError):
            await self._fetch(lambda request: httpx.Response(500, text="oops"))


if __name__ == "__main__":
    unittest.main()
