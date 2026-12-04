"""Per-account HTTP client reuse."""

from __future__ import annotations

import unittest

from src.transport_pool import TransportPool


class _FakeClient:
    def __init__(self) -> None:
        self.is_closed = False
        self.closed = 0

    async def aclose(self) -> None:
        self.closed += 1
        self.is_closed = True


class TransportPoolTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.pool = TransportPool()
        self.created: list[_FakeClient] = []

    def create(self) -> _FakeClient:
        client = _FakeClient()
        self.created.append(client)
        return client

    async def test_one_client_is_reused_per_account(self) -> None:
        for _ in range(3):
            async with self.pool.lease("acc-1", ("jt", ""), self.create) as client:
                self.assertIs(client, self.created[0])
        self.assertEqual(len(self.created), 1)
        self.assertEqual(self.created[0].closed, 0)

    async def test_accounts_never_share_a_client(self) -> None:
        async with (
            self.pool.lease("acc-1", ("jt-1", ""), self.create) as first,
            self.pool.lease("acc-2", ("jt-2", ""), self.create) as second,
        ):
            self.assertIsNot(first, second)
        self.assertEqual(len(self.created), 2)
        self.assertEqual(self.pool.clients, [first, second])

    async def test_a_changed_fingerprint_replaces_the_client(self) -> None:
        async with self.pool.lease("acc-1", ("jt-1", ""), self.create) as first:
            pass
        async with self.pool.lease("acc-1", ("jt-2", ""), self.create) as second:
            self.assertIsNot(first, second)
        self.assertEqual(first.closed, 1)
        self.assertEqual(second.closed, 0)
        self.assertEqual(self.pool.clients, [second])

    async def test_a_changed_proxy_replaces_the_client(self) -> None:
        async with self.pool.lease("acc-1", ("jt-1", ""), self.create) as first:
            pass
        async with self.pool.lease("acc-1", ("jt-1", "http://proxy"), self.create):
            pass
        self.assertEqual(first.closed, 1)
        self.assertEqual(len(self.created), 2)

    async def test_a_replaced_client_waits_for_its_users(self) -> None:
        async with self.pool.lease("acc-1", ("jt-1", ""), self.create) as first:
            async with self.pool.lease("acc-1", ("jt-2", ""), self.create) as second:
                self.assertIsNot(first, second)
                self.assertEqual(first.closed, 0, "still leased")
            self.assertEqual(first.closed, 0, "the outer request is still running")
        self.assertEqual(first.closed, 1)
        self.assertEqual(second.closed, 0)

    async def test_a_closed_client_is_replaced(self) -> None:
        async with self.pool.lease("acc-1", ("jt-1", ""), self.create) as first:
            pass
        first.is_closed = True
        async with self.pool.lease("acc-1", ("jt-1", ""), self.create) as second:
            self.assertIsNot(first, second)
        self.assertEqual(len(self.created), 2)

    async def test_closing_the_pool_closes_every_client(self) -> None:
        async with (
            self.pool.lease("acc-1", ("jt-1", ""), self.create) as first,
            self.pool.lease("acc-2", ("jt-2", ""), self.create) as second,
        ):
            await self.pool.close()
            self.assertEqual(self.pool.clients, [])
            self.assertEqual((first.closed, second.closed), (0, 0))
        self.assertTrue(all(client.closed == 1 for client in self.created))

    async def test_a_lease_released_by_an_error_still_frees_the_client(self) -> None:
        with self.assertRaises(RuntimeError):
            async with self.pool.lease("acc-1", ("jt-1", ""), self.create):
                raise RuntimeError("boom")
        async with self.pool.lease("acc-1", ("jt-2", ""), self.create):
            pass
        self.assertEqual(self.created[0].closed, 1)


if __name__ == "__main__":
    unittest.main()
