"""One SQLite connection owned by one worker, shared by requests and expiry scans."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from contextvars import copy_context
from functools import partial
import sqlite3

from .store import connect
from .waiting import changes


class Writer:
    def __init__(self, directory, notify):
        self.notify = notify
        self.directory = directory
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='yonder-writer')
        self.stack = ExitStack()
        self.db = None
        self.clock = None

    async def run(self, fn, *args, **options):
        # As with to_thread, don't carry request context over to the next call.
        if self.clock is not None:
            options['clock'] = self.clock
        call = partial(fn, self.directory, *args, connection=self.checkout(), **options)
        self.loop = asyncio.get_running_loop()
        def invoke():
            # Notify on the worker even if its awaiting task was cancelled.
            self.committed = False
            result = None
            try:
                result = call()
                return result
            finally:
                if self.committed and not self.loop.is_closed():
                    keys = changes(args[1] if len(args) > 1 else None, result)
                    if keys:
                        self.loop.call_soon_threadsafe(self.notify, keys)

        return await self.loop.run_in_executor(self.pool, copy_context().run, invoke)

    @contextmanager
    def checkout(self):
        try:
            if self.db is None:
                self.db = self.stack.enter_context(connect(self.directory))
            before = self.db.total_changes
            try:
                yield self.db
            finally:
                # Replays and business rejections may both leave a transaction open.
                if self.db.in_transaction:
                    self.db.rollback()
                elif self.db.total_changes != before and not self.loop.is_closed():
                    # A cancelled caller or rejected action can still commit. This
                    # is only a hint: even SQLite auto-rollback can change the counter.
                    self.committed = True
        except sqlite3.Error:
            # Even a failed commit may be durable. Discard, never retry here.
            self.discard()
            raise

    def discard(self):
        self.db = None
        self.stack.close()

    def shutdown(self):
        # A cancelled await doesn't stop an executing transaction. Queue close
        # behind it on the owning thread, then join the worker off the event loop.
        with self.pool:
            closed = self.pool.submit(self.discard)
        closed.result()
