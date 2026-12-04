"""The localized message catalogue and its formatting helpers."""

from __future__ import annotations

import asyncio
import string
import unittest
from datetime import UTC, datetime

from src import messages

CATALOGUE_KEYS = (
    "error.reauth_required",
    "error.plan_unsupported",
    "error.quota_exhausted",
    "error.upstream",
    "error.pat_refused",
    "error.refresh_refused",
    "error.identity",
    "error.empty_reply",
    "error.media_unsupported",
    "stream.interrupted",
    "usage.title",
    "usage.plan",
    "usage.line",
    "usage.exhausted",
    "usage.reset",
    "usage.cooldown",
    "usage.failed",
    "usage.select_model",
    "usage.reauth_required",
    "usage.invalid",
    "usage.unsupported",
    "usage.incompatible",
    "login.usage",
    "login.private_only",
    "login.in_progress",
    "login.instructions",
    "login.success",
    "login.failed",
    "login.expired",
    "login.cancelled",
    "login.nothing_to_cancel",
    "login.saving",
    "login.save_failed",
    "login.delete_pat_message",
    "login.reason.pat_refused",
    "login.reason.identity_unavailable",
    "login.reason.network_error",
    "login.reason.login_failed",
    "login.reason.account_mismatch",
    "provider.routing_detail",
    "provider.routing_exhausted",
    "provider.routing_timeout",
    "provider.routing_attempt_limit",
    "provider.reason.disabled",
    "provider.reason.cooling",
    "provider.reason.reauth_required",
    "provider.reason.not_logged_in",
    "provider.reason.invalid_credentials",
    "provider.reason.temporary",
    "provider.reason.rate_limit",
    "provider.reason.duplicate_account",
    "provider.reason.attempt_limit",
)


class CatalogueTest(unittest.TestCase):
    def test_every_language_has_every_key(self) -> None:
        for key in CATALOGUE_KEYS:
            for language in messages.LANGUAGES:
                with self.subTest(key=key, language=language):
                    self.assertTrue(messages.has(key))
                    self.assertTrue(messages.text(key, lang=language).strip())

    def test_every_language_uses_the_same_placeholders(self) -> None:
        def placeholders(key: str, language: str) -> set[str]:
            template = messages.text(key, lang=language)
            return {
                name
                for _, name, _, _ in string.Formatter().parse(template)
                if name is not None
            }

        for key in CATALOGUE_KEYS:
            expected = placeholders(key, messages.DEFAULT_LANGUAGE)
            for language in messages.LANGUAGES:
                with self.subTest(key=key, language=language):
                    self.assertEqual(placeholders(key, language), expected)

    def test_protocol_errors_name_a_catalogue_key(self) -> None:
        from src.qoder.errors import QoderError

        keys: set[str] = set()
        pending = [QoderError]
        while pending:
            error = pending.pop()
            pending.extend(error.__subclasses__())
            if error is not QoderError:
                keys.add(error.message_key)
        self.assertIn("error.device_timeout", keys)
        for key in keys:
            for language in messages.LANGUAGES:
                with self.subTest(key=key, language=language):
                    self.assertTrue(messages.has(key))

    def test_a_missing_key_is_an_error(self) -> None:
        with self.assertRaises(KeyError):
            messages.text("no.such.key")

    def test_the_status_messages_are_told_apart(self) -> None:
        for language in messages.LANGUAGES:
            with self.subTest(language=language):
                texts = {
                    messages.text(key, lang=language)
                    for key in (
                        "error.reauth_required",
                        "error.plan_unsupported",
                        "error.quota_exhausted",
                    )
                }
                self.assertEqual(len(texts), 3)

    def test_placeholders_are_filled_per_language(self) -> None:
        for language in messages.LANGUAGES:
            with self.subTest(language=language):
                line = messages.text(
                    "usage.line",
                    lang=language,
                    name="Credits",
                    used=1,
                    total=2,
                    unit="credits",
                    remaining=1,
                )
                self.assertIn("Credits", line)
                self.assertIn("1", line)
                self.assertIn("2", line)
                self.assertNotIn("{", line)

    def test_keys_built_at_runtime_exist(self) -> None:
        # src/usage.py and src/login.py compose these keys from a state or code.
        dynamic = [
            f"usage.{state}"
            for state in ("incompatible", "reauth_required", "unsupported", "invalid")
        ]
        dynamic += [
            f"login.reason.{code}"
            for code in (
                "pat_refused",
                "identity_unavailable",
                "network_error",
                "login_failed",
                "account_mismatch",
            )
        ]
        dynamic += [
            f"provider.reason.{status}"
            for status in (
                "disabled",
                "cooling",
                "reauth_required",
                "not_logged_in",
                "invalid_credentials",
                "temporary",
                "rate_limit",
                "duplicate_account",
                "attempt_limit",
            )
        ]
        for key in dynamic:
            for language in messages.LANGUAGES:
                with self.subTest(key=key, language=language):
                    self.assertTrue(messages.has(key))


class LanguageTest(unittest.TestCase):
    def tearDown(self) -> None:
        messages.set_language(messages.DEFAULT_LANGUAGE)

    def test_locales_are_normalized(self) -> None:
        self.assertEqual(messages.normalize_language("en-US"), "en-US")
        self.assertEqual(messages.normalize_language("en_GB"), "en-US")
        self.assertEqual(messages.normalize_language(" RU "), "ru-RU")
        self.assertEqual(messages.normalize_language("ja"), "ja-JP")
        self.assertEqual(messages.normalize_language("zh"), "zh-CN")
        self.assertEqual(messages.normalize_language("fr-FR"), "zh-CN")
        self.assertEqual(messages.normalize_language(None), "zh-CN")

    def test_an_explicit_language_overrides_the_default(self) -> None:
        messages.set_language("en-US")
        self.assertFalse(messages.is_auto())
        self.assertEqual(messages.language(), "en-US")
        self.assertEqual(
            messages.text("usage.failed"), messages.text("usage.failed", lang="en-US")
        )
        self.assertEqual(
            messages.text("usage.failed", lang="ja-JP"),
            messages.text("usage.failed", lang="ja"),
        )

    def test_an_unknown_language_falls_back_to_the_default(self) -> None:
        messages.set_language("klingon")
        self.assertEqual(messages.language(), messages.DEFAULT_LANGUAGE)

    def test_a_scoped_language_is_restored(self) -> None:
        messages.set_language("en-US")
        with messages.use_language("ru-RU"):
            self.assertEqual(messages.language(), "ru-RU")
        self.assertEqual(messages.language(), "en-US")

    def test_a_scoped_language_is_per_task(self) -> None:
        messages.set_language("en-US")
        seen: list[str] = []

        async def worker() -> None:
            with messages.use_language("ja-JP"):
                await asyncio.sleep(0)
                seen.append(messages.language())

        async def main() -> None:
            await asyncio.gather(worker())
            seen.append(messages.language())

        asyncio.run(main())
        self.assertEqual(seen, ["ja-JP", "en-US"])


class ResolveLanguageTest(unittest.IsolatedAsyncioTestCase):
    def tearDown(self) -> None:
        messages.set_language(messages.DEFAULT_LANGUAGE)

    async def test_a_fixed_language_ignores_the_host(self) -> None:
        messages.set_language("en-US")

        class _Context:
            def get_locale(self, _umo=None):
                raise AssertionError("the host must not be consulted")

        self.assertEqual(await messages.resolve_language(_Context(), "umo"), "en-US")

    async def test_auto_follows_the_session_locale(self) -> None:
        messages.set_language("auto")
        self.assertTrue(messages.is_auto())

        class _Context:
            def __init__(self) -> None:
                self.calls: list[str | None] = []

            def get_locale(self, umo=None):
                self.calls.append(umo)
                return "ja-JP"

        context = _Context()
        self.assertEqual(await messages.resolve_language(context, "umo-1"), "ja-JP")
        self.assertEqual(context.calls, ["umo-1"])

    async def test_auto_accepts_an_awaitable_locale(self) -> None:
        messages.set_language("auto")

        class _Context:
            async def get_locale(self, _umo=None):
                return "ru-RU"

        self.assertEqual(await messages.resolve_language(_Context()), "ru-RU")

    async def test_auto_falls_back_when_the_host_is_unusable(self) -> None:
        messages.set_language("auto")

        class _Broken:
            def get_locale(self, _umo=None):
                raise RuntimeError("boom")

        self.assertEqual(await messages.resolve_language(_Broken()), "zh-CN")
        self.assertEqual(await messages.resolve_language(None), "zh-CN")
        self.assertEqual(await messages.resolve_language(object()), "zh-CN")


class FormatTest(unittest.TestCase):
    def test_reset_times_follow_the_chat_language(self) -> None:
        moment = datetime(2026, 3, 9, 14, 5, tzinfo=UTC)
        now = datetime(2026, 3, 1, tzinfo=UTC)
        self.assertEqual(
            messages.format_datetime(moment, now, lang="en-US"), "Mar 9 14:05"
        )
        self.assertEqual(
            messages.format_datetime(moment, now, lang="ru-RU"), "9 мар. 14:05"
        )
        self.assertEqual(
            messages.format_datetime(moment, now, lang="zh-CN"), "3月9日 14:05"
        )
        self.assertEqual(
            messages.format_datetime(moment, now, lang="ja-JP"), "3月9日 14:05"
        )
        later = datetime(2027, 3, 9, 14, 5, tzinfo=UTC)
        self.assertEqual(
            messages.format_datetime(later, now, lang="en-US"), "Mar 9, 2027 14:05"
        )

    def test_a_cooldown_without_a_time_has_no_reset_suffix(self) -> None:
        for value in (None, True, "soon", float("nan"), float("inf")):
            with self.subTest(value=value):
                self.assertEqual(
                    messages.format_cooldown(value, lang="en-US"),
                    "The Qoder account's quota is cooling down.",
                )

    def test_a_cooldown_with_a_time_names_the_reset(self) -> None:
        text = messages.format_cooldown(1_800_000_000, lang="en-US")
        self.assertTrue(
            text.startswith("The Qoder account's quota is cooling down, resets ")
        )

    def test_routing_failures_name_each_account_and_its_reason(self) -> None:
        text = messages.format_routing_exhausted(
            "exhausted",
            [("acc-1", "cooling"), ("acc-2", "reauth_required"), ("acc-3", "mystery")],
            lang="en-US",
        )
        self.assertIn("acc-1: cooling down", text)
        self.assertIn("acc-2: sign-in expired", text)
        self.assertIn("acc-3: mystery", text)

    def test_routing_summaries_differ_by_reason(self) -> None:
        summaries = {
            messages.format_routing_exhausted(reason, [], lang="en-US")
            for reason in ("exhausted", "startup_timeout", "attempt_limit")
        }
        self.assertEqual(len(summaries), 3)
        self.assertEqual(
            messages.format_routing_exhausted("startup_timeout", [], lang="en-US"),
            messages.text("provider.routing_timeout", lang="en-US"),
        )


if __name__ == "__main__":
    unittest.main()
