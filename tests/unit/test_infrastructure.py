"""Routing budget, routing failures and credential sealing."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path

from src.credential_seal import FernetCredentialSealer
from src.credential_store import (
    SEALED_PREFIX,
    CredentialPersistenceError,
    CredentialSchemaError,
)
from src.provider_routing import (
    ROUTING_TIMEOUT_SECONDS,
    SOURCE_ATTEMPTS,
    RequestBudget,
    RoutingBudgetError,
    RoutingExhaustedError,
)


class RequestBudgetTest(unittest.TestCase):
    def test_attempts_are_counted_down(self) -> None:
        budget = RequestBudget(2)
        budget.consume()
        budget.consume()
        with self.assertRaises(RoutingBudgetError):
            budget.consume()

    def test_a_budget_of_zero_refuses_the_first_attempt(self) -> None:
        with self.assertRaises(RoutingBudgetError):
            RequestBudget(0).consume()

    def test_limits_are_conservative(self) -> None:
        self.assertGreaterEqual(ROUTING_TIMEOUT_SECONDS, 60)
        self.assertGreaterEqual(SOURCE_ATTEMPTS, 1)

    def test_an_exhausted_route_reports_each_account(self) -> None:
        error = RoutingExhaustedError([("acc-1", "cooling"), ("acc-2", "disabled")])
        self.assertEqual(error.failures, (("acc-1", "cooling"), ("acc-2", "disabled")))
        self.assertEqual(error.reason, "unavailable")
        self.assertIn("acc-1: cooling", str(error))
        self.assertEqual(
            RoutingExhaustedError([], "startup_timeout").reason, "startup_timeout"
        )


class SealerTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.key_path = Path(self._tmp.name) / "nested" / "credential.key"

    def test_a_record_round_trips_and_never_appears_in_the_ciphertext(self) -> None:
        sealer = FernetCredentialSealer(self.key_path)
        secret = '{"job_token":"jt-secret","refresh_token":"jrt-secret"}'
        sealed = sealer.seal(secret)
        self.assertTrue(sealed.startswith(SEALED_PREFIX))
        self.assertNotIn("jt-secret", sealed)
        self.assertEqual(sealer.open(sealed), secret)
        self.assertNotEqual(sealer.seal(secret), sealed, "each seal is unique")

    def test_the_key_is_created_private_and_reused(self) -> None:
        sealed = FernetCredentialSealer(self.key_path).seal("text")
        self.assertEqual(stat.S_IMODE(self.key_path.stat().st_mode), 0o600)
        self.assertEqual(FernetCredentialSealer(self.key_path).open(sealed), "text")

    def test_opening_without_a_key_asks_for_a_sign_in(self) -> None:
        sealer = FernetCredentialSealer(self.key_path)
        with self.assertRaises(CredentialSchemaError):
            sealer.open(SEALED_PREFIX + "anything")

    def test_a_damaged_key_or_record_is_reported(self) -> None:
        self.key_path.parent.mkdir(parents=True)
        self.key_path.write_bytes(b"not-a-fernet-key\n")
        with self.assertRaises(CredentialSchemaError):
            FernetCredentialSealer(self.key_path).seal("text")

        other = FernetCredentialSealer(self.key_path.with_name("other.key"))
        sealed = other.seal("text")
        with self.assertRaises(CredentialSchemaError):
            FernetCredentialSealer(self.key_path).open(sealed)
        with self.assertRaises(CredentialSchemaError):
            other.open(SEALED_PREFIX + "not-a-token")

    def test_an_unwritable_key_location_is_reported(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root ignores directory permissions")
        blocker = Path(self._tmp.name) / "blocker"
        blocker.write_text("file, not a directory")
        sealer = FernetCredentialSealer(blocker / "credential.key")
        with self.assertRaises(CredentialPersistenceError):
            sealer.seal("text")


if __name__ == "__main__":
    unittest.main()
