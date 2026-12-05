"""Qoder's model catalogue, checked against CLIProxyAPI's ``models_test.go``."""

from __future__ import annotations

import json
import unittest
from collections.abc import Callable
from typing import Any

import httpx

from src.qoder import models
from src.qoder.cosy import QoderUser
from src.qoder.errors import QoderAuthError, QoderError, QoderPlanError

USER = QoderUser(uid="u-1", token="jt-1", machine_id="m-1")

LISTING = """{"chat":[
    {"key":"auto","display_name":"Auto","enable":true},
    {"key":"qfmodel","display_name":"Qwen3.8-Flash","enable":true},
    {"key":"qmodel_38max","display_name":"Qwen3.8-Max","enable":true},
    {"key":"ultimate","display_name":"Ultimate","enable":false}
],"assistant":[]}"""


class ParseModelsTest(unittest.TestCase):
    def test_keeps_enabled_routable_models(self) -> None:
        parsed = models.parse_models(LISTING)
        self.assertEqual([model.key for model in parsed], ["qfmodel", "qmodel_38max"])
        self.assertEqual(parsed[0].id, "Qwen3.8-Flash")

    def test_the_app_scene_comes_first_and_keeps_chat_only_models(self) -> None:
        parsed = models.parse_models(
            {
                "app": [
                    {"key": "auto", "enable": True},
                    {"key": "fast", "enable": True},
                    {"key": "qmodel_38max", "enable": True},
                    {"key": "ultimate", "enable": False},
                ],
                "chat": [
                    {"key": "qmodel_38max", "enable": True},
                    {"key": "jmodel", "enable": True},
                    {"key": "fast", "enable": True},
                    {"key": "performance", "enable": False},
                ],
            }
        )
        self.assertEqual(
            [model.key for model in parsed], ["fast", "qmodel_38max", "jmodel"]
        )

    def test_the_listing_states_each_model_s_capabilities(self) -> None:
        parsed = models.parse_models(
            {
                "app": [
                    {
                        "key": "mmodel_latest",
                        "display_name": "MiniMax-M4",
                        "enable": True,
                        "max_input_tokens": 180000,
                        "context_config": {
                            "1M": {"token_count": 1000000},
                            "200K": {"token_count": 200000, "is_default": True},
                        },
                        "thinking_config": {
                            "enabled": {
                                "efforts": {"xhigh": {"is_default": True}, "low": {}},
                                "is_default": True,
                            }
                        },
                    },
                    {
                        "key": "efficient",
                        "display_name": "Efficient",
                        "enable": True,
                        "is_reasoning": False,
                        "max_input_tokens": 200000,
                        "context_config": {
                            "200K": {"token_count": 200000, "is_default": True}
                        },
                    },
                ]
            }
        )
        thinking, plain = parsed
        # The default window is what Qoder's own client asks for; the listing's
        # max_input_tokens is not a window.
        self.assertEqual(thinking.context_length, 200000)
        self.assertEqual(thinking.max_input_tokens, 180000)
        self.assertEqual(thinking.windows, (200000, 1000000))
        self.assertEqual(thinking.efforts, ("low", "xhigh"))
        self.assertEqual(thinking.reasoning_effort, "xhigh")
        self.assertTrue(thinking.enable_thinking)
        self.assertEqual(plain.windows, (200000,))
        self.assertEqual(plain.efforts, ())
        self.assertFalse(plain.enable_thinking)
        self.assertEqual(plain.reasoning_effort, "medium")
        self.assertTrue(plain.is_tier)
        self.assertFalse(thinking.is_tier)

    def test_the_listing_states_what_a_model_costs(self) -> None:
        parsed = models.parse_models(
            {
                "app": [
                    {
                        "key": "mmodel_latest",
                        "display_name": "MiniMax-M4",
                        "enable": True,
                        "price_factor": 0.16,
                        "original_price_factor": 0.2,
                    },
                    {
                        "key": "efficient",
                        "display_name": "Efficient",
                        "enable": True,
                        "is_free": True,
                    },
                    {
                        "key": "qmodel_38max",
                        "display_name": "Qwen3.8-Max",
                        "enable": True,
                        "price_factor": 0.5,
                        "promotion": {
                            "active": False,
                            "discount_factor": 0.4,
                            "before_promotion_price_factor": 0.5,
                            "window_start": "22:00",
                            "window_end": "08:00",
                            "timezone": "Asia/Singapore",
                            "badge": {"zh": "错峰 4 折", "en": "Off-Peak 60% off"},
                            "description": {"en": "Off-Peak 60% off"},
                        },
                    },
                    {
                        "key": "jmodel",
                        "display_name": "Step-5",
                        "enable": True,
                        "price_factor": 0.09,
                        "promotion": {
                            "active": True,
                            "discount_factor": 0.3,
                            "before_promotion_price_factor": 0.3,
                        },
                    },
                ]
            }
        )
        discounted, free, idle, running = parsed
        self.assertEqual((discounted.rate, discounted.rate_was), (0.16, 0.2))
        self.assertFalse(discounted.free)
        # A price of nothing is free only when no running discount took it there.
        self.assertEqual((free.rate, free.rate_was, free.free), (0.0, 0.0, True))
        self.assertEqual(idle.rate, 0.5)
        self.assertEqual(idle.rate_was, 0.0)
        self.assertFalse(idle.free)
        assert idle.promotion is not None
        self.assertEqual(idle.promotion.badge["zh"], "错峰 4 折")
        self.assertEqual(idle.promotion.window_start, "22:00")
        self.assertEqual((running.rate, running.rate_was), (0.09, 0.3))
        self.assertFalse(running.free)

    def test_the_shipped_catalogue_covers_the_live_line_up(self) -> None:
        shipped = models.offline_models()
        self.assertEqual(shipped, list(models.FALLBACK_MODELS))
        self.assertIn("MiniMax-M4", [model.id for model in shipped])
        self.assertEqual(
            [model.key for model in shipped if model.is_tier],
            ["ultimate", "fast", "efficient"],
        )
        self.assertTrue(all(model.windows for model in shipped))
        self.assertTrue(
            all(model.enable_thinking == bool(model.efforts) for model in shipped)
        )

    def test_an_empty_listing_has_no_models(self) -> None:
        self.assertEqual(models.parse_models("{}"), [])
        self.assertEqual(models.parse_models('{"chat":[]}'), [])

    def test_invalid_json_is_an_error(self) -> None:
        with self.assertRaises(QoderError):
            models.parse_models("not json")

    def test_a_decoded_listing_is_accepted(self) -> None:
        parsed = models.parse_models(json.loads(LISTING))
        self.assertEqual(len(parsed), 2)

    def test_routability(self) -> None:
        self.assertFalse(models.is_routable_model(""))
        self.assertFalse(models.is_routable_model("  "))
        self.assertFalse(models.is_routable_model("auto"))
        self.assertFalse(models.is_routable_model("default"))
        self.assertTrue(models.is_routable_model("qfmodel"))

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

    async def test_an_expired_login_is_not_read_as_an_empty_listing(self) -> None:
        expired = {"code": "105", "message": "Login expired"}
        with self.assertRaises(QoderAuthError):
            await self._fetch(lambda request: httpx.Response(200, json=expired))


if __name__ == "__main__":
    unittest.main()
