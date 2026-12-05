"""Qoder's account quota: the request, the envelope and the credit pools.

The endpoint and its validation mirror ``usage_test.go`` in CLIProxyAPI; the
pool fields and their aliases mirror magpie's ``parseUsage``.
"""

from __future__ import annotations

import unittest
from collections.abc import Callable
from typing import Any

import httpx

from src.qoder import usage
from src.qoder.errors import QoderAuthError, QoderError

ENVELOPE = {
    "displayMode": "qoder",
    "qoderUsage": {
        "userType": "pro",
        "userQuota": {"name": "Credits", "total": 100, "used": 25, "unit": "credits"},
    },
}


def envelope(**qoder_usage: Any) -> dict[str, Any]:
    return {"displayMode": "qoder", "qoderUsage": qoder_usage}


class ParseUsageTest(unittest.TestCase):
    def test_reads_the_plan_and_the_pool(self) -> None:
        parsed = usage.parse_usage(ENVELOPE)
        self.assertEqual(parsed.plan, "pro")
        self.assertEqual(len(parsed.pools), 1)
        pool = parsed.pools[0]
        self.assertEqual(pool.name, "Credits")
        self.assertEqual(pool.used, 25)
        self.assertEqual(pool.total, 100)
        self.assertEqual(pool.remaining, 75)
        self.assertEqual(pool.unit, "credits")
        self.assertEqual(pool.display(), "25 / 100 credits")
        self.assertFalse(pool.exhausted)
        self.assertFalse(parsed.exhausted)

    def test_snake_case_aliases(self) -> None:
        parsed = usage.parse_usage(
            envelope(user_type="pro", user_quota={"total": 10, "used": 4})
        )
        self.assertEqual(parsed.plan, "pro")
        self.assertEqual(parsed.pools[0].total, 10)
        self.assertEqual(parsed.pools[0].used, 4)
        self.assertEqual(parsed.pools[0].name, "Credits")

    def test_remaining_implies_used(self) -> None:
        parsed = usage.parse_usage(envelope(userQuota={"total": 100, "remaining": 30}))
        self.assertEqual(parsed.pools[0].used, 70)

    def test_cap_is_read_as_the_total(self) -> None:
        parsed = usage.parse_usage(envelope(userQuota={"cap": 50, "used": 10}))
        self.assertEqual(parsed.pools[0].total, 50)

    def test_used_is_clamped_to_the_total(self) -> None:
        parsed = usage.parse_usage(envelope(userQuota={"total": 10, "used": 99}))
        self.assertEqual(parsed.pools[0].used, 10)
        self.assertTrue(parsed.pools[0].exhausted)
        self.assertTrue(parsed.exhausted)

    def test_every_pool_is_read(self) -> None:
        parsed = usage.parse_usage(
            envelope(
                userType="pro",
                userQuota={"total": 100, "used": 100},
                addOnQuota={"total": 50, "used": 0},
                orgResourcePackage={"total": 20, "used": 5},
                dedicatedResourcePackages=[{"total": 7, "used": 1}],
            )
        )
        self.assertEqual(
            [pool.name for pool in parsed.pools],
            ["Credits", "Add-on credits", "Shared credits", "Dedicated credits"],
        )
        # One pool still has credits, so the account is not out of them.
        self.assertFalse(parsed.exhausted)

    def test_a_dedicated_package_carries_its_title_and_expiry(self) -> None:
        parsed = usage.parse_usage(
            envelope(
                expiresAt=1798819200000,
                dedicatedResourcePackages=[
                    {
                        "name": "act-20261203-307",
                        "total": 10000,
                        "used": 0,
                        "expiresAt": 1796659139000,
                        "displayLabels": [
                            {
                                "dimension": "description",
                                "valueI18n": {"zh-CN": "SOTA 专属积分：…"},
                            },
                            {
                                "dimension": "title",
                                "valueI18n": {
                                    "en-US": "SOTA Exclusive Credits",
                                    "zh-CN": "SOTA 专属积分",
                                },
                            },
                        ],
                    }
                ],
            )
        )
        pool = parsed.pools[0]
        self.assertEqual(pool.name, "act-20261203-307")
        self.assertEqual(
            pool.titles,
            {"en-US": "SOTA Exclusive Credits", "zh-CN": "SOTA 专属积分"},
        )
        self.assertEqual(pool.expires_at_ms, 1796659139000)
        self.assertEqual(pool.resets_at_ms, 0)

    def test_two_packages_under_one_title_are_numbered(self) -> None:
        title = [
            {
                "dimension": "title",
                "valueI18n": {
                    "en-US": "SOTA Exclusive Credits",
                    "zh-CN": "SOTA 专属积分",
                },
            }
        ]
        parsed = usage.parse_usage(
            envelope(
                dedicatedResourcePackages=[
                    {"name": "act-1", "total": 100, "used": 0, "displayLabels": title},
                    {"name": "act-2", "total": 50, "used": 0, "displayLabels": title},
                ]
            )
        )
        self.assertEqual(
            [pool.titles for pool in parsed.pools],
            [
                {"en-US": "SOTA Exclusive Credits", "zh-CN": "SOTA 专属积分"},
                {"en-US": "SOTA Exclusive Credits 2", "zh-CN": "SOTA 专属积分 2"},
            ],
        )

    def test_an_account_out_of_every_pool_is_exhausted(self) -> None:
        parsed = usage.parse_usage(
            envelope(
                userQuota={"total": 100, "used": 100},
                addOnQuota={"total": 5, "used": 5},
            )
        )
        self.assertTrue(parsed.exhausted)

    def test_the_plan_is_named_by_its_tier(self) -> None:
        for user_type, name in (
            ("personal_standard", "Free"),
            ("personal_pro", "Pro"),
            ("personal_ultra", "Ultra"),
        ):
            with self.subTest(user_type=user_type):
                parsed = usage.parse_usage(envelope(userType=user_type))
                self.assertEqual(parsed.plan, name)

    def test_a_free_account_with_no_pool_reads_as_no_credits(self) -> None:
        parsed = usage.parse_usage(envelope(userType="personal_standard"))
        self.assertEqual(len(parsed.pools), 1)
        self.assertEqual(parsed.pools[0].total, 0)
        self.assertEqual(parsed.pools[0].display(), "0 / 0 credits")

    def test_the_plan_expiry_is_the_reset_of_its_credits(self) -> None:
        parsed = usage.parse_usage(
            envelope(
                userQuota={"total": 100, "used": 1},
                expiresAt="2099-01-01T00:00:00Z",
            )
        )
        self.assertGreater(parsed.until_ms, 0)
        self.assertEqual(parsed.pools[0].resets_at_ms, parsed.until_ms)

    def test_an_enterprise_envelope_names_no_pools(self) -> None:
        parsed = usage.parse_usage({"displayMode": "enterprise"})
        self.assertTrue(parsed.enterprise)
        self.assertEqual(parsed.plan, "Enterprise")
        self.assertEqual(parsed.pools, ())

    def test_an_unknown_display_mode_is_an_error(self) -> None:
        with self.assertRaises(QoderError):
            usage.parse_usage({"displayMode": "something-else"})

    def test_missing_quota_data_is_an_error(self) -> None:
        with self.assertRaises(QoderError):
            usage.parse_usage({"displayMode": "qoder"})
        with self.assertRaises(QoderError):
            usage.parse_usage({"displayMode": "qoder", "qoderUsage": None})

    def test_invalid_json_is_an_error(self) -> None:
        with self.assertRaises(QoderError):
            usage.parse_usage("not json")

    def test_a_pool_without_numbers_is_skipped(self) -> None:
        parsed = usage.parse_usage(
            envelope(userQuota={"name": "Credits"}, addOnQuota={"total": 5, "used": 1})
        )
        self.assertEqual([pool.name for pool in parsed.pools], ["Add-on credits"])

    def test_fractional_amounts_keep_their_decimals(self) -> None:
        parsed = usage.parse_usage(envelope(userQuota={"total": 10, "used": 2.5}))
        self.assertEqual(parsed.pools[0].display(), "2.50 / 10 credits")


class FetchUsageTest(unittest.IsolatedAsyncioTestCase):
    async def _fetch(
        self, handler: Callable[[httpx.Request], httpx.Response], token: str = "dt-test"
    ) -> usage.Usage:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await usage.fetch_usage(client, token)

    async def test_the_request_carries_the_qoder_client_headers(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["method"] = request.method
            seen["path"] = request.url.path
            seen["host"] = request.url.host
            seen["authorization"] = request.headers.get("authorization")
            seen["client_type"] = request.headers.get("cosy-clienttype")
            seen["user_agent"] = request.headers.get("user-agent")
            return httpx.Response(200, json=ENVELOPE)

        parsed = await self._fetch(handler)
        self.assertEqual(seen["method"], "GET")
        self.assertEqual(seen["host"], "openapi.qoder.sh")
        self.assertEqual(seen["path"], "/sash/api/v2/me/usage")
        self.assertEqual(seen["authorization"], "Bearer dt-test")
        self.assertEqual(seen["client_type"], "10")
        self.assertEqual(seen["user_agent"], "Qoder")
        self.assertEqual(parsed.pools[0].used, 25)

    async def test_a_job_token_is_accepted_for_a_pat_account(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["authorization"] = request.headers.get("authorization")
            return httpx.Response(200, json=ENVELOPE)

        await self._fetch(handler, token="jt-live")
        self.assertEqual(seen["authorization"], "Bearer jt-live")

    async def test_a_refused_token_is_an_auth_error(self) -> None:
        with self.assertRaises(QoderAuthError):
            await self._fetch(lambda request: httpx.Response(401, text="{}"))

    async def test_an_expired_login_is_not_read_as_an_unknown_envelope(self) -> None:
        expired = {"code": "105", "message": "Login expired"}
        with self.assertRaises(QoderAuthError):
            await self._fetch(lambda request: httpx.Response(200, json=expired))

    async def test_a_missing_token_never_reaches_qoder(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json=ENVELOPE)

        with self.assertRaises(QoderError):
            await self._fetch(handler, token="   ")
        self.assertEqual(calls, 0)


if __name__ == "__main__":
    unittest.main()
