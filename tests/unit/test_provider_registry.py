"""Account storage, migration and routing behind the single gateway source."""

from __future__ import annotations

import json
import unittest
from typing import Any

from src import credential_store as store
from src.provider_registry import ACCOUNTS_KEY, ROUTING_KEY, ProviderRegistry
from tests.unit.support import (
    PT,
    FakeConfig,
    FakeSealer,
    account,
    account_ids,
    config,
    coordinator,
    gateway_source,
    record,
    stored_key,
)


def registry(conf: FakeConfig, *, sealer: Any = None) -> ProviderRegistry:
    return coordinator(conf, sealer=sealer).providers


def gateway(conf: FakeConfig) -> dict[str, Any]:
    return next(
        s
        for s in conf["provider_sources"]
        if s.get("type") == PT and s.get("oauth_gateway") is True
    )


class MigrationTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_fresh_configuration_gets_an_empty_gateway(self) -> None:
        conf = FakeConfig({"provider_sources": [], "provider": []})
        await registry(conf).migrate()
        self.assertEqual([s["id"] for s in conf["provider_sources"]], [PT])
        self.assertIs(gateway(conf)["oauth_gateway"], True)
        self.assertEqual(gateway(conf)["key"], "")
        self.assertEqual(gateway(conf)[ACCOUNTS_KEY], [])
        self.assertIsNone(gateway(conf)[ROUTING_KEY]["default_account_id"])
        self.assertEqual(conf.saved, 1)

    async def test_legacy_account_sources_move_into_the_gateway(self) -> None:
        legacy_key = record(job_token="jt-legacy", uid="u-legacy")
        conf = FakeConfig(
            {
                "provider_sources": [
                    {
                        "id": "qoder-a",
                        "type": PT,
                        "key": legacy_key,
                        "timeout": 30,
                        "custom_extra_body": {"a": 1},
                    },
                    {"id": "openai-1", "type": "openai_chat_completion", "key": "sk"},
                ],
                "provider": [
                    {
                        "id": "qoder/qfmodel",
                        "type": PT,
                        "provider_source_id": "qoder-a",
                    },
                    {
                        "id": "gpt-4o",
                        "type": "openai_chat_completion",
                        "provider_source_id": "openai-1",
                    },
                ],
            }
        )
        await registry(conf).migrate()

        self.assertEqual([s["id"] for s in conf["provider_sources"]], [PT, "openai-1"])
        self.assertEqual(account_ids(conf), ["qoder-a"])
        self.assertEqual(gateway(conf)[ACCOUNTS_KEY][0]["key"], legacy_key)
        self.assertEqual(gateway(conf)[ACCOUNTS_KEY][0]["name"], "qoder-a")
        self.assertEqual(
            gateway(conf)[ACCOUNTS_KEY][0]["credential_mode"], store.DEVICE
        )
        self.assertEqual(gateway(conf)[ROUTING_KEY]["default_account_id"], "qoder-a")
        self.assertEqual(
            gateway(conf)[ROUTING_KEY]["models"], {"qoder/qfmodel": "qoder-a"}
        )
        models = conf["provider"]
        self.assertEqual(models[0]["provider_source_id"], PT)
        self.assertEqual(models[0]["timeout"], 30)
        self.assertEqual(models[0]["custom_extra_body"], {"a": 1})
        self.assertEqual(models[1], conf["provider"][1])
        self.assertEqual(models[1]["provider_source_id"], "openai-1")

    async def test_a_model_without_a_source_binds_to_the_default_account(self) -> None:
        conf = FakeConfig(
            {
                "provider_sources": [{"id": "qoder-a", "type": PT, "key": record()}],
                "provider": [{"id": "qoder/qfmodel", "type": PT}],
            }
        )
        await registry(conf).migrate()
        self.assertEqual(conf["provider"][0]["provider_source_id"], PT)
        self.assertEqual(
            gateway(conf)[ROUTING_KEY]["models"], {"qoder/qfmodel": "qoder-a"}
        )

    async def test_a_model_override_wins_over_the_legacy_source(self) -> None:
        conf = FakeConfig(
            {
                "provider_sources": [
                    {"id": "qoder-a", "type": PT, "key": record(), "timeout": 30}
                ],
                "provider": [
                    {
                        "id": "qoder/qfmodel",
                        "type": PT,
                        "provider_source_id": "qoder-a",
                        "timeout": 5,
                    }
                ],
            }
        )
        await registry(conf).migrate()
        self.assertEqual(conf["provider"][0]["timeout"], 5)

    async def test_migrating_twice_changes_nothing(self) -> None:
        conf = config(account("acc-1"))
        conf["provider"] = [
            {"id": "qoder/qfmodel", "type": PT, "provider_source_id": PT}
        ]
        await registry(conf).migrate()
        saved = conf.saved
        before = json.dumps(conf, sort_keys=True)
        await registry(conf).migrate()
        self.assertEqual(json.dumps(conf, sort_keys=True), before)
        self.assertEqual(conf.saved, saved)

    async def test_a_default_left_by_a_deleted_account_is_repaired(self) -> None:
        conf = config(account("acc-1"))
        gateway(conf)[ROUTING_KEY]["default_account_id"] = "gone"
        await registry(conf).migrate()
        self.assertEqual(gateway(conf)[ROUTING_KEY]["default_account_id"], "acc-1")

    async def test_two_gateways_are_rejected(self) -> None:
        conf = FakeConfig(
            {
                "provider_sources": [
                    gateway_source(),
                    {"id": "second", "type": PT, "oauth_gateway": True},
                ],
                "provider": [],
            }
        )
        with self.assertRaises(store.CredentialSourceError):
            await registry(conf).migrate()

    async def test_a_foreign_source_using_the_gateway_id_is_rejected(self) -> None:
        conf = FakeConfig(
            {
                "provider_sources": [
                    {"id": PT, "type": "openai_chat_completion", "key": "sk"}
                ],
                "provider": [],
            }
        )
        with self.assertRaises(store.CredentialSourceError):
            await registry(conf).migrate()

    async def test_duplicate_source_ids_are_rejected(self) -> None:
        conf = config(account("acc-1"), account("acc-1"))
        with self.assertRaises(store.CredentialSourceError):
            await registry(conf).migrate()

    async def test_a_failed_save_leaves_the_configuration_untouched(self) -> None:
        class _FailingConfig(FakeConfig):
            async def save_config_async(self) -> bool:
                self.saved += 1
                raise OSError("disk full")

        conf = _FailingConfig(
            {
                "provider_sources": [{"id": "qoder-a", "type": PT, "key": record()}],
                "provider": [],
            }
        )
        with self.assertRaises(store.CredentialPersistenceError):
            await registry(conf).migrate()
        self.assertEqual(
            [s["id"] for s in conf["provider_sources"]],
            ["qoder-a"],
            "the legacy source must survive a failed migration",
        )


class LoginStorageTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_new_login_is_stored_as_an_account(self) -> None:
        conf = config()
        creds = {
            "job_token": "jt",
            "refresh_token": "jrt",
            "expires": 123,
            "uid": "u",
            "email": "e@example.com",
            "name": "E",
            "machine_id": "m",
            "credential_mode": store.PAT,
            "personal_token": "pt-x",
        }
        await registry(conf).save_login("acc-1", "  Work  ", creds, creating=True)
        self.assertEqual(account_ids(conf), ["acc-1"])
        saved = gateway(conf)[ACCOUNTS_KEY][0]
        self.assertEqual(saved["name"], "Work")
        self.assertEqual(saved["type"], PT)
        self.assertTrue(saved["enable"])
        self.assertEqual(saved["oauth_routing_mode"], "fixed")
        self.assertEqual(saved["credential_mode"], store.PAT)
        self.assertEqual(stored_key(conf, "acc-1")["personal_token"], "pt-x")
        self.assertEqual(conf.saved, 1)
        self.assertEqual(gateway(conf)[ROUTING_KEY]["default_account_id"], "acc-1")

    async def test_a_login_is_sealed_when_a_sealer_is_set(self) -> None:
        conf = config()
        await registry(conf, sealer=FakeSealer()).save_login(
            "acc-1", "Work", {"job_token": "jt-secret"}, creating=True
        )
        key = gateway(conf)[ACCOUNTS_KEY][0]["key"]
        self.assertTrue(store.is_sealed(key))
        self.assertNotIn("jt-secret", key)
        self.assertEqual(
            stored_key(conf, "acc-1", FakeSealer())["job_token"], "jt-secret"
        )

    async def test_a_creating_login_never_revives_an_existing_id(self) -> None:
        conf = config(account("acc-1"))
        with self.assertRaises(store.CredentialSourceError) as caught:
            await registry(conf).save_login(
                "acc-1", "Other", {"job_token": "jt"}, creating=True
            )
        self.assertEqual(caught.exception.code, "provider_exists")

    async def test_signing_in_again_keeps_the_machine_identity(self) -> None:
        conf = config(account("acc-1", machine_id="fixed-machine", cooldown_until=99))
        await registry(conf).save_login(
            "acc-1",
            "Renamed",
            {"job_token": "jt-2", "machine_id": "new-machine"},
            creating=False,
        )
        stored = stored_key(conf, "acc-1")
        self.assertEqual(stored["machine_id"], "fixed-machine")
        self.assertEqual(stored["job_token"], "jt-2")
        self.assertNotIn("cooldown_until", stored)
        self.assertEqual(gateway(conf)[ACCOUNTS_KEY][0]["name"], "a@example.com")

    async def test_a_cooldown_is_cleared_by_a_fresh_login(self) -> None:
        conf = config(account("acc-1", cooldown_until=99))
        await registry(conf).save_login(
            "acc-1", "a@example.com", {"job_token": "jt-2"}, creating=False
        )
        self.assertNotIn("cooldown_until", stored_key(conf, "acc-1"))

    async def test_a_name_must_be_one_to_eighty_characters(self) -> None:
        conf = config()
        for name in ("", "   ", "x" * 81, None, 7):
            with (
                self.subTest(name=name),
                self.assertRaises(store.CredentialSourceError) as caught,
            ):
                await registry(conf).save_login(
                    "acc-1", name, {"job_token": "jt"}, creating=True
                )
            self.assertEqual(caught.exception.code, "invalid_name")
        self.assertEqual(account_ids(conf), [])

    async def test_a_failed_save_does_not_leave_a_half_added_account(self) -> None:
        class _FailingConfig(FakeConfig):
            async def save_config_async(self) -> bool:
                self.saved += 1
                raise OSError("disk full")

        conf = _FailingConfig(config())
        with self.assertRaises(store.CredentialPersistenceError):
            await registry(conf).save_login(
                "acc-1", "Work", {"job_token": "jt"}, creating=True
            )
        self.assertEqual(account_ids(conf), [])
        self.assertIsNone(gateway(conf)[ROUTING_KEY]["default_account_id"])

    async def test_an_account_is_found_by_its_uid(self) -> None:
        conf = config(account("acc-1", uid="u-1"), account("acc-2", uid="u-2"))
        providers = registry(conf)
        self.assertEqual(providers.find_by_uid("u-2"), "acc-2")
        self.assertIsNone(providers.find_by_uid("u-3"))
        self.assertIsNone(providers.find_by_uid(""))

    async def test_an_unreadable_record_is_not_matched_by_uid(self) -> None:
        conf = config(account("acc-1", key="not-json"))
        self.assertIsNone(registry(conf).find_by_uid("u-1"))

    async def test_new_ids_are_unique_and_recognisable(self) -> None:
        conf = config(account("acc-1"))
        source_id = registry(conf).new_id()
        self.assertTrue(source_id.startswith("qoder-oauth-"))
        self.assertNotIn(source_id, account_ids(conf))


class SealingTest(unittest.IsolatedAsyncioTestCase):
    async def test_plaintext_records_are_sealed_once(self) -> None:
        conf = config(
            account("acc-1", job_token="jt-1"),
            account("acc-2", key="not-json"),
            account("acc-3", key=""),
        )
        providers = registry(conf, sealer=FakeSealer())
        self.assertEqual(await providers.seal_stored_credentials(), 1)
        keys = [a["key"] for a in gateway(conf)[ACCOUNTS_KEY]]
        self.assertTrue(store.is_sealed(keys[0]))
        self.assertEqual(keys[1], "not-json")
        self.assertEqual(keys[2], "")
        self.assertEqual(stored_key(conf, "acc-1", FakeSealer())["job_token"], "jt-1")
        saved = conf.saved
        self.assertEqual(await providers.seal_stored_credentials(), 0)
        self.assertEqual(conf.saved, saved)

    async def test_nothing_happens_without_a_sealer(self) -> None:
        conf = config(account("acc-1"))
        self.assertEqual(await registry(conf).seal_stored_credentials(), 0)
        self.assertEqual(conf.saved, 0)


class EditTest(unittest.IsolatedAsyncioTestCase):
    async def test_metadata_is_updated(self) -> None:
        conf = config(account("acc-1"))
        await registry(conf).edit(
            "acc-1", name="  New name ", enabled=False, routing_mode="auto"
        )
        saved = gateway(conf)[ACCOUNTS_KEY][0]
        self.assertEqual(saved["name"], "New name")
        self.assertFalse(saved["enable"])
        self.assertEqual(saved["oauth_routing_mode"], "auto")

    async def test_invalid_edits_are_rejected(self) -> None:
        conf = config(account("acc-1"))
        providers = registry(conf)
        cases = (
            ({}, "invalid_request"),
            ({"enabled": "yes"}, "invalid_request"),
            ({"routing_mode": "round_robin"}, "invalid_request"),
            ({"name": ""}, "invalid_name"),
        )
        for kwargs, code in cases:
            with (
                self.subTest(kwargs=kwargs),
                self.assertRaises(store.CredentialSourceError) as caught,
            ):
                await providers.edit("acc-1", **kwargs)
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(conf.saved, 0)

    async def test_an_unknown_account_is_rejected(self) -> None:
        conf = config(account("acc-1"))
        with self.assertRaises(store.CredentialSourceError) as caught:
            await registry(conf).edit("acc-2", name="x")
        self.assertEqual(caught.exception.code, "provider_not_found")

    async def test_the_default_account_cannot_be_deleted(self) -> None:
        conf = config(account("acc-1"))
        with self.assertRaises(store.CredentialSourceError) as caught:
            await registry(conf).edit("acc-1", delete=True)
        self.assertEqual(caught.exception.code, "account_in_use")

    async def test_an_account_bound_to_a_model_cannot_be_deleted(self) -> None:
        conf = config(account("acc-1"), account("acc-2"))
        gateway(conf)[ROUTING_KEY]["models"]["qoder/qfmodel"] = "acc-2"
        conf["provider"] = [
            {"id": "qoder/qfmodel", "type": PT, "provider_source_id": PT}
        ]
        with self.assertRaises(store.CredentialSourceError) as caught:
            await registry(conf).edit("acc-2", delete=True)
        self.assertEqual(caught.exception.code, "account_in_use")

    async def test_an_account_named_by_a_model_cannot_be_deleted(self) -> None:
        conf = config(account("acc-1"), account("acc-2"))
        conf["provider"] = [
            {"id": "qoder/qfmodel", "type": PT, "provider_source_id": "acc-2"}
        ]
        with self.assertRaises(store.CredentialSourceError) as caught:
            await registry(conf).edit("acc-2", delete=True)
        self.assertEqual(caught.exception.code, "account_has_models")

    async def test_an_unused_account_is_deleted_with_its_bindings(self) -> None:
        conf = config(account("acc-1"), account("acc-2"))
        # The binding for acc-2 names a model that AstrBot no longer has.
        gateway(conf)[ROUTING_KEY]["models"] = {
            "qoder/gone": "acc-2",
            "qoder/b": "acc-1",
        }
        conf["provider"] = [{"id": "qoder/b", "type": PT, "provider_source_id": PT}]
        providers = registry(conf)
        await providers.edit("acc-2", delete=True)
        self.assertEqual(account_ids(conf), ["acc-1"])
        self.assertEqual(gateway(conf)[ROUTING_KEY]["models"], {"qoder/b": "acc-1"})
        self.assertEqual(gateway(conf)[ROUTING_KEY]["default_account_id"], "acc-1")
        with self.assertRaises(store.CredentialSourceError):
            providers.enabled("acc-2")

    async def test_a_failed_save_keeps_the_account(self) -> None:
        class _FailingConfig(FakeConfig):
            async def save_config_async(self) -> bool:
                self.saved += 1
                raise OSError("disk full")

        conf = _FailingConfig(config(account("acc-1"), account("acc-2")))
        with self.assertRaises(store.CredentialPersistenceError):
            await registry(conf).edit("acc-2", delete=True)
        self.assertEqual(account_ids(conf), ["acc-1", "acc-2"])


class RoutingTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.conf = config(account("acc-1"), account("acc-2", routing_mode="auto"))
        self.conf["provider"] = [
            {"id": "qoder/qfmodel", "type": PT, "provider_source_id": PT},
            {"id": "qoder/other", "type": PT, "provider_source_id": PT},
            {
                "id": "gpt-4o",
                "type": "openai_chat_completion",
                "provider_source_id": "openai-1",
            },
        ]
        self.providers = registry(self.conf)

    async def test_the_default_account_can_be_changed(self) -> None:
        await self.providers.update_routing("acc-2")
        self.assertEqual(gateway(self.conf)[ROUTING_KEY]["default_account_id"], "acc-2")

    async def test_a_model_can_be_bound_to_an_account(self) -> None:
        await self.providers.update_routing("acc-2", model_id="qoder/other")
        self.assertEqual(
            gateway(self.conf)[ROUTING_KEY]["models"], {"qoder/other": "acc-2"}
        )
        self.assertEqual(self.providers.model_binding("qoder/other"), "acc-2")
        self.assertIsNone(self.providers.model_binding("qoder/qfmodel"))

    async def test_a_model_binding_can_be_cleared(self) -> None:
        await self.providers.update_routing("acc-2", model_id="qoder/other")
        await self.providers.update_routing(None, model_id="qoder/other")
        self.assertEqual(gateway(self.conf)[ROUTING_KEY]["models"], {})

    async def test_a_model_field_binding_is_written_to_the_model(self) -> None:
        self.conf["provider"][0]["oauth_account_id"] = ""
        await self.providers.update_routing("acc-2", model_id="qoder/qfmodel")
        self.assertEqual(self.conf["provider"][0]["oauth_account_id"], "acc-2")
        self.assertEqual(gateway(self.conf)[ROUTING_KEY]["models"], {})
        await self.providers.update_routing(None, model_id="qoder/qfmodel")
        self.assertEqual(self.conf["provider"][0]["oauth_account_id"], "")

    async def test_unknown_accounts_and_models_are_rejected(self) -> None:
        with self.assertRaises(store.CredentialSourceError) as caught:
            await self.providers.update_routing("acc-9")
        self.assertEqual(caught.exception.code, "provider_not_found")
        with self.assertRaises(store.CredentialSourceError) as caught:
            await self.providers.update_routing("acc-1", model_id="gpt-4o")
        self.assertEqual(caught.exception.code, "model_not_found")
        with self.assertRaises(store.CredentialSourceError) as caught:
            await self.providers.update_routing(None)
        self.assertEqual(caught.exception.code, "invalid_request")
        self.assertEqual(self.conf.saved, 0)

    def test_a_model_resolves_to_its_account_then_the_default(self) -> None:
        gateway(self.conf)[ROUTING_KEY]["models"]["qoder/other"] = "acc-2"
        self.assertEqual(self.providers.resolve_model("qoder/other", "legacy"), "acc-2")
        self.assertEqual(
            self.providers.resolve_model("qoder/qfmodel", "legacy"), "acc-1"
        )
        self.assertEqual(self.providers.resolve_model(None, "legacy"), "acc-1")

    def test_the_routing_view_lists_only_subscription_models(self) -> None:
        view = self.providers.routing_view()
        self.assertEqual(view["default_account_id"], "acc-1")
        self.assertEqual(
            view["models"],
            [
                {"id": "qoder/qfmodel", "account_id": None},
                {"id": "qoder/other", "account_id": None},
            ],
        )

    def test_candidates_follow_the_routing_mode(self) -> None:
        self.assertEqual(self.providers.candidates("acc-1"), ["acc-1"])
        self.assertEqual(self.providers.candidates("acc-2"), ["acc-2", "acc-1"])

    def test_disabled_accounts_are_reported(self) -> None:
        self.assertTrue(self.providers.enabled("acc-1"))
        self.providers.ensure_enabled("acc-1")
        gateway(self.conf)[ACCOUNTS_KEY][0]["enable"] = False
        self.assertFalse(self.providers.enabled("acc-1"))
        with self.assertRaises(store.ProviderDisabledError):
            self.providers.ensure_enabled("acc-1")

    def test_routing_mode_defaults_to_fixed(self) -> None:
        del gateway(self.conf)[ACCOUNTS_KEY][0]["oauth_routing_mode"]
        self.assertEqual(self.providers.routing_mode("acc-1"), "fixed")
        gateway(self.conf)[ACCOUNTS_KEY][1]["oauth_routing_mode"] = "nonsense"
        self.assertEqual(self.providers.routing_mode("acc-2"), "fixed")


if __name__ == "__main__":
    unittest.main()
