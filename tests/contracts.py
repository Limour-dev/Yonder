"""Shared contract fixtures. No imports from test modules."""

from datetime import datetime, timedelta

from tests.guild import GuildTest, NOW, POST

DUE = '2030-01-02T03:05:05.000000+00:00'
DURATION = {'duration_seconds': 60}
OPT_IN = DURATION | {'allow_abandon': True}
OPTIONS = OPT_IN | {'extension_seconds': 30}
NOTE = '已尝试离线转换，缺少原始字典。'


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
