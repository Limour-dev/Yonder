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
                if self.mailbox is None:
                    uri = mailbox.start(self.db)
                    # Keep the live database open across failed checkouts, including SQLITE_BUSY.
                    self.keeper = sqlite3.connect(uri, uri=True)
                    self.mailbox = uri
                else:
                    mailbox.attach(self.db, self.mailbox)
                self.db.mailbox_budget = memory_budget
            try:
                yield self.db
            finally:
                # Replays and business rejections may both leave a transaction open.
                if self.db.in_transaction:
                    self.db.rollback()
        except sqlite3.Error:
            # A failed commit may be durable. Recycle the connection, never retry here.
            self.close_connection()
            raise

    @contextmanager
    def reader(self):
        with connect(self.directory, readonly=True) as db:
            if uri := self.mailbox:
                mailbox.attach(db, uri)
            yield db

    def close_connection(self):
        self.db = None
        self.stack.close()

    def discard(self):
        self.close_connection()
        if self.mailbox is not None:
            self.keeper.close()
            self.mailbox = None

    def shutdown(self):
        # A cancelled await doesn't stop an executing transaction. Queue close
        # behind it on the owning thread, then join the worker off the event loop.
        with self.pool:
            closed = self.pool.submit(self.discard)
        closed.result()
