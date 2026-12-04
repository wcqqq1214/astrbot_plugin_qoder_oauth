"""Account-scoped Qoder credential coordination.

Every test runs against a fake AstrBot configuration manager: no network, no
AstrBot import and no real credential.
"""

from __future__ import annotations

import asyncio
import json
import time
import unittest
from typing import Any

from src import credential_store as store
from tests.unit.support import (
    FAR,
    PT,
    FakeConfig,
    FakeSealer,
    account,
    config,
    coordinator,
    stored_key,
)


class SchemaTest(unittest.TestCase):
    def test_round_trips_a_record(self) -> None:
        record = {
            "job_token": "jt",
            "refresh_token": "jrt",
            "expires": FAR,
            "uid": "u",
            "email": "e",
            "name": "n",
            "machine_id": "m",
            "personal_token": "pt-x",
            "device_token": "dt",
            "device_refresh_token": "drt",
            "device_expires": FAR,
            "credential_mode": "pat",
        }
        stored = json.loads(store.dump_credentials(record))
        self.assertEqual(stored["schema_version"], 1)
        self.assertEqual(store.parse_credentials(json.dumps(stored)), stored)

    def test_unknown_fields_are_dropped(self) -> None:
        stored = json.loads(store.dump_credentials({"job_token": "jt", "extra": 1}))
        self.assertNotIn("extra", stored)
        self.assertEqual(stored["job_token"], "jt")

    def test_a_sealed_record_needs_the_sealer(self) -> None:
        sealed = store.dump_credentials({"job_token": "jt"}, FakeSealer())
        self.assertTrue(store.is_sealed(sealed))
        with self.assertRaises(store.CredentialSchemaError):
            store.parse_credentials(sealed)
        self.assertEqual(
            store.parse_credentials(sealed, FakeSealer())["job_token"], "jt"
        )

    def test_a_future_schema_fails_closed(self) -> None:
        with self.assertRaises(store.CredentialSchemaError):
            store.parse_credentials('{"schema_version": 2, "job_token": "jt"}')

    def test_a_record_that_is_not_json_fails_closed(self) -> None:
        for raw in ("jt-raw-token", "[1, 2]", '"text"'):
            with self.subTest(raw=raw), self.assertRaises(store.CredentialSchemaError):
                store.parse_credentials(raw)

    def test_an_empty_key_is_no_credential(self) -> None:
        for raw in ("", "   ", None, [], {}):
            with self.subTest(raw=raw):
                self.assertEqual(store.parse_credentials(raw), {})


class SnapshotTest(unittest.TestCase):
    def test_reads_every_field(self) -> None:
        snapshot = coordinator(
            config(account(personal_token="pt-x", mode="pat"))
        ).read_snapshot("acc-1")
        self.assertEqual(snapshot.job_token, "jt-1")
        self.assertEqual(snapshot.refresh_token, "jrt-1")
        self.assertEqual(snapshot.uid, "u-1")
        self.assertEqual(snapshot.email, "a@example.com")
        self.assertEqual(snapshot.machine_id, "11111111-2222-4333-8444-555555555555")
        self.assertEqual(snapshot.personal_token, "pt-x")
        self.assertEqual(snapshot.credential_mode, "pat")
        self.assertEqual(snapshot.identity, "u-1")

    def test_the_quota_token_prefers_a_live_device_token(self) -> None:
        live = coordinator(
            config(account(device_token="dt", device_expires=FAR))
        ).read_snapshot("acc-1")
        self.assertEqual(live.usage_token(), "dt")
        spent = coordinator(
            config(account(device_token="dt", device_expires=1))
        ).read_snapshot("acc-1")
        self.assertEqual(spent.usage_token(), "jt-1")

    def test_refreshability(self) -> None:
        self.assertTrue(
            coordinator(config(account())).read_snapshot("acc-1").can_refresh
        )
        self.assertTrue(
            coordinator(config(account(refresh_token="", personal_token="pt-x")))
            .read_snapshot("acc-1")
            .can_refresh
        )
        self.assertFalse(
            coordinator(config(account(refresh_token="", personal_token="")))
            .read_snapshot("acc-1")
            .can_refresh
        )

    def test_a_missing_account_is_reported(self) -> None:
        with self.assertRaises(store.CredentialSourceError) as caught:
            coordinator(config(account())).source("acc-2")
        self.assertEqual(caught.exception.code, "provider_not_found")

    def test_no_account_at_all_reads_as_not_signed_in(self) -> None:
        with self.assertRaises(store.CredentialsNotConfiguredError):
            coordinator(config()).source(PT)


class RefreshTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_live_token_is_returned_unchanged(self) -> None:
        conf = config(account())
        snapshot = await coordinator(conf).get_snapshot("acc-1")
        self.assertEqual(snapshot.job_token, "jt-1")
        self.assertEqual(conf.saved, 0)

    async def test_a_token_near_expiry_is_refreshed_and_persisted(self) -> None:
        conf = config(account(expires=int(time.time()) + 60))
        seen: dict[str, Any] = {}

        async def refresh(creds: dict[str, Any], proxy: str | None) -> dict[str, Any]:
            seen["creds"] = creds
            seen["proxy"] = proxy
            return {
                **creds,
                "job_token": "jt-2",
                "refresh_token": "jrt-2",
                "expires": FAR,
            }

        snapshot = await coordinator(conf, refresh=refresh).get_snapshot("acc-1")
        self.assertEqual(snapshot.job_token, "jt-2")
        self.assertEqual(snapshot.refresh_token, "jrt-2")
        self.assertEqual(seen["creds"]["refresh_token"], "jrt-1")
        self.assertEqual(seen["creds"]["uid"], "u-1")
        self.assertEqual(conf.saved, 1)
        self.assertEqual(stored_key(conf, "acc-1")["job_token"], "jt-2")

    async def test_a_forced_refresh_runs_even_when_live(self) -> None:
        conf = config(account())

        async def refresh(creds: dict[str, Any], _proxy: str | None) -> dict[str, Any]:
            return {**creds, "job_token": "jt-2", "refresh_token": "jrt-2"}

        snapshot = await coordinator(conf, refresh=refresh).get_snapshot(
            "acc-1", force_refresh=True
        )
        self.assertEqual(snapshot.job_token, "jt-2")

    async def test_a_login_replaced_during_refresh_is_not_overwritten(self) -> None:
        conf = config(account(expires=1))

        async def refresh(creds: dict[str, Any], _proxy: str | None) -> dict[str, Any]:
            # Another login lands while this refresh is in flight.
            record = json.loads(conf["provider_sources"][0]["oauth_accounts"][0]["key"])
            record.update(job_token="jt-other", refresh_token="jrt-other")
            conf["provider_sources"][0]["oauth_accounts"][0]["key"] = json.dumps(record)
            return {**creds, "job_token": "jt-2", "refresh_token": "jrt-2"}

        snapshot = await coordinator(conf, refresh=refresh).get_snapshot("acc-1")
        self.assertEqual(snapshot.job_token, "jt-other")
        self.assertEqual(conf.saved, 0)

    async def test_a_failed_refresh_keeps_a_live_token(self) -> None:
        conf = config(account(expires=int(time.time()) + 60))

        async def refresh(_creds: dict[str, Any], _proxy: str | None) -> dict[str, Any]:
            raise OSError("network down")

        snapshot = await coordinator(conf, refresh=refresh).get_snapshot("acc-1")
        self.assertEqual(snapshot.job_token, "jt-1")
        self.assertEqual(conf.saved, 0)

    async def test_a_failed_refresh_of_a_spent_token_is_a_refresh_error(self) -> None:
        conf = config(account(expires=1))

        async def refresh(_creds: dict[str, Any], _proxy: str | None) -> dict[str, Any]:
            raise OSError("network down")

        with self.assertRaises(store.CredentialRefreshError):
            await coordinator(conf, refresh=refresh).get_snapshot("acc-1")

    async def test_a_refused_refresh_asks_for_a_sign_in(self) -> None:
        conf = config(account(expires=1))

        async def refresh(_creds: dict[str, Any], _proxy: str | None) -> dict[str, Any]:
            raise store.ReauthenticationRequiredError("refused")

        coordinator_ = coordinator(conf, refresh=refresh)
        with self.assertRaises(store.ReauthenticationRequiredError):
            await coordinator_.get_snapshot("acc-1")
        self.assertEqual(coordinator_.status("acc-1").state, "reauth_required")

    async def test_a_spent_token_without_a_way_to_renew_asks_for_a_sign_in(
        self,
    ) -> None:
        conf = config(account(expires=1, refresh_token="", personal_token=""))
        with self.assertRaises(store.ReauthenticationRequiredError):
            await coordinator(conf).get_snapshot("acc-1")

    async def test_a_live_token_without_a_way_to_renew_is_kept(self) -> None:
        snapshot = await coordinator(
            config(account(refresh_token="", personal_token=""))
        ).get_snapshot("acc-1")
        self.assertEqual(snapshot.job_token, "jt-1")

    async def test_an_unsigned_in_account_is_reported(self) -> None:
        with self.assertRaises(store.CredentialsNotConfiguredError):
            await coordinator(config(account(job_token=""))).get_snapshot("acc-1")

    async def test_a_cooling_account_is_reported(self) -> None:
        conf = config(account(cooldown_until=FAR))
        with self.assertRaises(store.CredentialCooldownError) as caught:
            await coordinator(conf).get_snapshot("acc-1")
        self.assertEqual(caught.exception.cooldown_until, FAR)

    async def test_a_cooldown_can_be_skipped_for_a_quota_lookup(self) -> None:
        conf = config(account(cooldown_until=FAR))
        snapshot = await coordinator(conf).get_snapshot("acc-1", check_cooldown=False)
        self.assertEqual(snapshot.job_token, "jt-1")

    async def test_a_superseded_save_that_still_holds_the_credential_is_accepted(
        self,
    ) -> None:
        # AstrBot reports False when a newer snapshot superseded this write; the
        # newer snapshot was taken from the same config object and carries it.
        conf = config(account(expires=1), commit=False)

        async def refresh(creds: dict[str, Any], _proxy: str | None) -> dict[str, Any]:
            return {**creds, "job_token": "jt-2", "refresh_token": "jrt-2"}

        snapshot = await coordinator(conf, refresh=refresh).get_snapshot("acc-1")
        self.assertEqual(snapshot.job_token, "jt-2")

    async def test_a_save_replaced_by_another_login_is_not_confirmed(self) -> None:
        class _ReplacingConfig(FakeConfig):
            async def save_config_async(self) -> bool:
                record = json.loads(
                    self["provider_sources"][0]["oauth_accounts"][0]["key"]
                )
                record.update(job_token="jt-other", refresh_token="jrt-other")
                self["provider_sources"][0]["oauth_accounts"][0]["key"] = json.dumps(
                    record
                )
                return False

        conf = _ReplacingConfig(config(account(expires=1)))

        async def refresh(creds: dict[str, Any], _proxy: str | None) -> dict[str, Any]:
            return {**creds, "job_token": "jt-2", "refresh_token": "jrt-2"}

        with self.assertRaises(store.CredentialPersistenceError):
            await coordinator(conf, refresh=refresh).get_snapshot("acc-1")

    async def test_a_saved_record_is_sealed_when_a_sealer_is_set(self) -> None:
        conf = config(account(expires=1))

        async def refresh(creds: dict[str, Any], _proxy: str | None) -> dict[str, Any]:
            return {**creds, "job_token": "jt-2", "refresh_token": "jrt-2"}

        await coordinator(conf, refresh=refresh, sealer=FakeSealer()).get_snapshot(
            "acc-1"
        )
        key = conf["provider_sources"][0]["oauth_accounts"][0]["key"]
        self.assertTrue(store.is_sealed(key))
        self.assertNotIn("jt-2", key)


class DeviceRefreshTest(unittest.IsolatedAsyncioTestCase):
    async def test_rotates_the_device_pair(self) -> None:
        conf = config(account(device_token="dt", device_refresh_token="drt"))

        async def rotate(token: str, proxy: str | None) -> dict[str, Any]:
            self.assertEqual(token, "drt")
            return {
                "device_token": "dt-2",
                "device_refresh_token": "drt-2",
                "device_expires": FAR,
            }

        snapshot = await coordinator(conf, refresh_device=rotate).refresh_device_token(
            "acc-1"
        )
        self.assertEqual(snapshot.device_token, "dt-2")
        self.assertEqual(snapshot.device_refresh_token, "drt-2")
        self.assertEqual(snapshot.job_token, "jt-1")

    async def test_a_refused_device_refresh_asks_for_a_sign_in(self) -> None:
        conf = config(account(device_refresh_token="drt"))

        async def rotate(_token: str, _proxy: str | None) -> dict[str, Any]:
            raise store.ReauthenticationRequiredError("refused")

        with self.assertRaises(store.ReauthenticationRequiredError):
            await coordinator(conf, refresh_device=rotate).refresh_device_token("acc-1")

    async def test_any_other_failure_is_a_refresh_error(self) -> None:
        conf = config(account(device_refresh_token="drt"))

        async def rotate(_token: str, _proxy: str | None) -> dict[str, Any]:
            raise OSError("network down")

        with self.assertRaises(store.CredentialRefreshError):
            await coordinator(conf, refresh_device=rotate).refresh_device_token("acc-1")

    async def test_an_account_without_a_device_refresh_token_asks_for_a_sign_in(
        self,
    ) -> None:
        with self.assertRaises(store.ReauthenticationRequiredError):
            await coordinator(config(account())).refresh_device_token("acc-1")


class CooldownTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_cooldown_is_persisted(self) -> None:
        conf = config(account())
        persisted = await coordinator(conf).mark_cooling("acc-1", FAR, reason="quota")
        self.assertEqual(persisted.cooldown_until, FAR)
        self.assertEqual(persisted.cooldown_reason, "quota")
        self.assertEqual(coordinator(conf).status("acc-1").state, "cooling")

    async def test_a_cooldown_never_overwrites_a_newer_login(self) -> None:
        conf = config(account())
        coordinator_ = coordinator(conf)
        record = json.loads(conf["provider_sources"][0]["oauth_accounts"][0]["key"])
        record["job_token"] = "jt-new"
        conf["provider_sources"][0]["oauth_accounts"][0]["key"] = json.dumps(record)
        persisted = await coordinator_.mark_cooling(
            "acc-1", FAR, expected_job_token="jt-1"
        )
        self.assertIsNone(persisted.cooldown_until)
        self.assertEqual(conf.saved, 0)


class UsageTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_reading_is_cached_and_shared(self) -> None:
        conf = config(account())
        calls = 0

        async def fetch(_snapshot: store.CredentialSnapshot) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0)
            return {"plan": "Pro", "pools": []}

        coordinator_ = coordinator(conf)
        first, second = await asyncio.gather(
            coordinator_.get_usage("acc-1", fetch),
            coordinator_.get_usage("acc-1", fetch),
        )
        self.assertEqual(calls, 1)
        self.assertEqual(first, second)
        await coordinator_.get_usage("acc-1", fetch)
        self.assertEqual(calls, 1)
        await coordinator_.get_usage("acc-1", fetch, force_refresh=True)
        self.assertEqual(calls, 2)

    async def test_a_failed_lookup_is_not_cached(self) -> None:
        conf = config(account())
        calls = 0

        async def fetch(_snapshot: store.CredentialSnapshot) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            raise OSError("network down")

        coordinator_ = coordinator(conf)
        for _ in range(2):
            with self.assertRaises(OSError):
                await coordinator_.get_usage("acc-1", fetch)
        self.assertEqual(calls, 2)


class StatusTest(unittest.TestCase):
    def test_states(self) -> None:
        self.assertEqual(coordinator(config(account())).status("acc-1").state, "ready")
        self.assertEqual(
            coordinator(config(account(job_token=""))).status("acc-1").state,
            "not_logged_in",
        )
        self.assertEqual(
            coordinator(config(account(cooldown_until=FAR))).status("acc-1").state,
            "cooling",
        )
        self.assertEqual(coordinator(config()).status(PT).state, "not_logged_in")
        self.assertEqual(
            coordinator(config(account(expires=1, refresh_token="", personal_token="")))
            .status("acc-1")
            .state,
            "reauth_required",
        )
        broken = config(account())
        broken["provider_sources"][0]["oauth_accounts"][0]["key"] = "not-json"
        self.assertEqual(coordinator(broken).status("acc-1").state, "invalid")

    def test_the_account_view_carries_no_credential(self) -> None:
        conf = config(account(personal_token="pt-secret", device_token="dt-secret"))
        view = coordinator(conf).account_view("acc-1")
        self.assertEqual(view["id"], "acc-1")
        self.assertEqual(view["name"], "a@example.com")
        self.assertEqual(view["email"], "a@example.com")
        self.assertEqual(view["uid"], "u-1")
        self.assertEqual(view["status"], "ready")
        self.assertEqual(view["credential_mode"], "device")
        self.assertTrue(view["enabled"])
        self.assertEqual(view["routing_mode"], "fixed")
        self.assertTrue(view["account_revision"])
        rendered = json.dumps(view)
        for secret in ("jt-1", "jrt-1", "pt-secret", "dt-secret"):
            self.assertNotIn(secret, rendered)

    def test_the_revision_follows_the_login(self) -> None:
        first = coordinator(config(account())).account_view("acc-1")["account_revision"]
        second = coordinator(config(account())).account_view("acc-1")[
            "account_revision"
        ]
        self.assertNotEqual(first, second, "the revision is per process")
        other = coordinator(config(account(job_token="jt-2"))).account_view("acc-1")[
            "account_revision"
        ]
        self.assertNotEqual(first, other)

    def test_inference_availability(self) -> None:
        self.assertEqual(
            coordinator(config(account()))
            .ensure_inference_available("acc-1")
            .job_token,
            "jt-1",
        )
        with self.assertRaises(store.ProviderDisabledError):
            coordinator(config(account(enable=False))).ensure_inference_available(
                "acc-1"
            )
        with self.assertRaises(store.CredentialCooldownError):
            coordinator(config(account(cooldown_until=FAR))).ensure_inference_available(
                "acc-1"
            )
        with self.assertRaises(store.ReauthenticationRequiredError):
            coordinator(
                config(account(expires=1, refresh_token="", personal_token=""))
            ).ensure_inference_available("acc-1")

    def test_marking_reauthentication_ignores_a_replaced_login(self) -> None:
        conf = config(account())
        coordinator_ = coordinator(conf)
        old = coordinator_.read_snapshot("acc-1")
        record = json.loads(conf["provider_sources"][0]["oauth_accounts"][0]["key"])
        record["job_token"] = "jt-new"
        conf["provider_sources"][0]["oauth_accounts"][0]["key"] = json.dumps(record)
        coordinator_.mark_reauthentication(old)
        self.assertEqual(coordinator_.status("acc-1").state, "ready")
        coordinator_.mark_reauthentication(coordinator_.read_snapshot("acc-1"))
        self.assertEqual(coordinator_.status("acc-1").state, "reauth_required")


if __name__ == "__main__":
    unittest.main()
