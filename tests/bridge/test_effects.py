"""Crash boundaries between a Yonder letter and an external service."""
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock

from bridge.effects import OutcomeUnknown
from bridge.runtime import Letter


class Effects(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)

    def letter(self, mid='m'):
        return Letter(Mock(home=self.home), 'room', {'message_id': mid}, 'text')

    async def test_concurrent_delivery_and_independent_operations(self):
        started, finish = asyncio.Event(), asyncio.Event()

        async def execute():
            started.set()
            await finish.wait()
            return {'status': 'accepted'}

        operation = asyncio.create_task(self.letter().perform('forward', execute))
        other = AsyncMock(return_value={'status': 'rejected'})
        try:
            await asyncio.wait_for(started.wait(), 3)
            with self.assertRaises(OutcomeUnknown):
                await self.letter().perform('forward', other)
            other.assert_not_awaited()
            for letter, name in [(self.letter(), 'archive'), (self.letter('n'), 'forward')]:
                self.assertEqual(await letter.perform(name, other), {'status': 'rejected'})
        finally:
            finish.set()
            await operation
        self.assertEqual(await self.letter().perform('forward', other), {'status': 'accepted'})
        self.assertEqual(other.await_count, 2)

    async def test_cancelled_dispatch_requires_read_only_reconciliation(self):
        started = asyncio.Event()

        async def send():
            started.set()
            await asyncio.Future()

        op = asyncio.create_task(self.letter().perform('send', send))
        await asyncio.wait_for(started.wait(), 3)
        op.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await op
        resend = AsyncMock()
        lookup = AsyncMock(side_effect=[None, {'status': 'delivered'}])
        for reconcile in (None, lookup):
            with self.assertRaises(OutcomeUnknown):
                await self.letter().perform('send', resend, reconcile=reconcile)
        for _ in range(2):
            result = await self.letter().perform('send', resend, reconcile=lookup)
            self.assertEqual(result, {'status': 'delivered'})
        self.assertEqual(lookup.await_count, 2)
        resend.assert_not_awaited()

    async def test_missing_or_unrecordable_receipt_never_reissues(self):
        for name, execute in [('timeout', AsyncMock(side_effect=TimeoutError())),
                              ('unknown', AsyncMock(return_value=None)),
                              ('invalid', AsyncMock(return_value=float('nan')))]:
            for _ in range(2):
                with self.assertRaises(OutcomeUnknown):
                    await self.letter().perform(name, execute)
            execute.assert_awaited_once()
