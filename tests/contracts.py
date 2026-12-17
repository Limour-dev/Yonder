"""Shared contract fixtures. No imports from test modules."""

from datetime import datetime, timedelta

from tests.guild import GuildTest, NOW, POST
from yonder import store

DUE = '2030-01-02T03:05:05.000000+00:00'
DURATION = {'duration_seconds': 60}
OPTIONS = DURATION | {'extension_seconds': 30}
NOTE = '已尝试离线转换，缺少原始字典。'


def ballot(refund, initial=500):
    if refund == initial:
        return dict(publisher_refund_g=refund, performance='rejected', liability='none')
    if not refund:
        return dict(publisher_refund_g=0, performance='full', liability='none')
    return dict(publisher_refund_g=refund, performance='partial', liability='none', license_items=['section 1'])


def at(seconds, micros=0):
    stamp = datetime.fromisoformat(NOW) + timedelta(seconds=seconds, microseconds=micros)
    return stamp.isoformat(timespec='microseconds')


class ContractCase(GuildTest):
    def start_contract(self, options, deposit=100):
        post = self.call(self.a, 'post', POST | options | {'deposit_g': deposit})
        self.task = {'task_id': post['task_id']}
        self.take = self.task | options | {'version': 1}
        self.claim = self.call(self.b, 'take', self.take)
        self.ref = {'attempt_id': self.claim['attempt_id']}

    def show(self):
        return self.call(self.a, 'show', self.task)

    def assert_funded_posts(self, *receipts):
        """Only A has posted, in receipt order; no subsequent contract changes."""
        with store.connect(self.path, readonly=True) as db:
            store.check_database(db)
            for table in ('tasks', 'contracts', "accounts WHERE kind='reward'", "events WHERE action='post'"):
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0], len(receipts), table)
            funds = db.execute("SELECT event_id,reference,amount_g FROM transfers WHERE kind='fund' ORDER BY seq")
            self.assertEqual(list(map(tuple, funds)), [
                (int(r['event_id'], 16), int(r['task_id'], 16), POST['reward_g']) for r in receipts])
        wallet = self.call(self.a, 'wallet')
        escrow = len(receipts) * POST['reward_g']
        self.assertEqual((wallet['available_g'], wallet['escrow_g']), (1000 - escrow, escrow))
