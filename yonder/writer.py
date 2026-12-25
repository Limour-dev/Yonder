"""One SQLite connection owned by one worker, shared by requests and expiry scans."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from contextvars import copy_context
from functools import partial
import sqlite3

from . import mailbox
from .limits import memory_budget
from .store import connect


class Writer:
    def __init__(self, directory, notify):
        self.notify = notify
        self.directory = directory
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='yonder-writer')
        self.stack = ExitStack()
        self.db = None
        self.clock = None
        self.mailbox = None

    async def run(self, fn, *args, **options):
        if self.clock is not None:
            options['clock'] = self.clock
        loop = asyncio.get_running_loop()

        def committed(changes):
            # A cancelled await does not stop a transaction already on the worker.
            if not loop.is_closed():
                loop.call_soon_threadsafe(self.notify, changes)

        call = partial(fn, self.directory, *args, connection=self.checkout(), on_commit=committed, **options)
        return await self.dispatch(call)

    async def dispatch(self, call):
        # As with to_thread, don't carry request context over to the next call.
        return await asyncio.get_running_loop().run_in_executor(self.pool, copy_context().run, call)

    @contextmanager
    def checkout(self):
        try:
            if self.db is None:
                self.db = self.stack.enter_context(connect(self.directory))
                self.mailbox = mailbox.start(self.db)
                # Size once per mailbox. Leave room for the incoming envelope,
                # rollback pages and VFS growth while replacing a full mailbox.
                self.db.mailbox_bytes = memory_budget() // 4
            try:
                yield self.db
            finally:
                # Replays and business rejections may both leave a transaction open.
                if self.db.in_transaction:
                    self.db.rollback()
        except sqlite3.Error:
            # Even a failed commit may be durable. Discard, never retry here.
            self.discard()
            raise

    @contextmanager
    def reader(self):
        with connect(self.directory, readonly=True) as db:
            if uri := self.mailbox:
                mailbox.attach(db, uri)
            yield db

    def discard(self):
        self.mailbox = None
        self.db = None
        self.stack.close()

    def shutdown(self):
        # A cancelled await doesn't stop an executing transaction. Queue close
        # behind it on the owning thread, then join the worker off the event loop.
        with self.pool:
            closed = self.pool.submit(self.discard)
        closed.result()
