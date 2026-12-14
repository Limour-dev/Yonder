"""Move a single online backup to an empty directory and reconcile both startup sweeps."""

from functools import partial
import shutil

from tests.client import ClientCase
from yonder import server
from yonder.store import DB_NAME, initialize


def source_time():
    return '2020-01-01T00:00:00.000000+00:00'


def serve_source():
    # Only the original test process runs in the past. The backup, inspection
    # and replacement service use the normal CLI and the real UTC clock.
    server.execute = partial(server.execute, clock=source_time)
    server.expire_due = partial(server.expire_due, clock=source_time)
    server.main()


class NodeRecovery(ClientCase):
    def boot(self):
        initialize(self.guild, 1000, clock=source_time, rare_names=['星'])
        self.start_process('-c', 'from tests.test_recovery import serve_source; serve_source()',
                           'serve', self.guild)

    def test_select_snapshot_resume_and_replay(self):
        a = self.cli('A', 'join', '', self.guild / 'root.invite')
        invitation = self.root / 'b.invite'
        self.cli('A', 'invite', invitation)
        b = self.cli('B', 'join', '', invitation)
        lost = self.root / 'lost.invite'
        invite = self.cli('A', 'invite', lost)['invite_id']
        old = self.cli('A', 'me')['credential_id']
        shutil.copytree(self.root / 'A', self.root / 'old')

        # Retain successful receipts outside the node, with their exact retry arguments.
        receipts = {}

        def save(who, *args):
            receipt = self.cli(who, *args)
            receipts[who, args] = receipt
            return receipt

        auction = self.cli('A', 'rare-names')['items'][0]['auction_id']
        low = save('A', 'bid-name', auction, '--amount', '40', '--key', 'first')['event_id']
        terms = ('--duration-seconds', '60', '--allow-abandon', '--extension-seconds', '30')
        task = save('A', 'post', 'job', '--criteria', 'text', '--reward', '500', '--deposit', '100',
                    *terms, '--key', 'post')['task_id']
        take = save('B', 'take', task, '--version', '1', *terms, '--key', 'take')
        attempt = take['attempt_id']
        stale = self.root / 'earlier'
        self.server_command('backup', self.guild, stale)
        earlier_events = {receipt['event_id'] for receipt in receipts.values()}

        new = save('A', 'rotate', '--credential-id', old)['credential_id']
        save('A', 'revoke-invite', invite)
        top = save('B', 'bid-name', auction, '--amount', '70', '--key', 'top')
        high = top['event_id']
        extension = save('B', 'extend', attempt, '--add-deposit', '100', '--key', 'extend')
        latest = self.root / 'latest'
        self.server_command('backup', self.guild, latest)
        self.stop()

        # Both copies pass database checks, have the right identity and show
        # one overdue attempt and one overdue auction. Only one matches the receipts.
        events = [receipt['event_id'] for receipt in receipts.values()]
        options = ['--credential-id', old, '--credential-id', new, '--invite-id', invite,
                   '--bid-id', low, '--bid-id', high, '--task-id', task, '--attempt-id', attempt]
        for event in events:
            options.extend(['--event-id', event])
        earlier = self.inspect(stale, *options)
        current = self.inspect(latest, *options)
        expected = {e: 'present' if e in earlier_events else 'missing' for e in events}
        self.assertEqual(earlier['event_states'], expected)
        self.assertEqual(earlier['credential_states'], {old: 'active', new: 'missing'})
        self.assertEqual(earlier['invite_states'], {invite: 'unused'})
        self.assertEqual(earlier['bid_states'], {low: 'pending_award', high: 'missing'})
        self.assertEqual(current['event_states'], dict.fromkeys(events, 'present'))
        self.assertEqual(current['credential_states'], {old: 'revoked', new: 'active'})
        self.assertEqual(current['invite_states'], {invite: 'revoked'})
        self.assertEqual(current['bid_states'], {low: 'outbid', high: 'pending_award'})
        for report, receipt, bid, deposit in [(earlier, take, 40, 100), (current, extension, 70, 200)]:
            self.assertEqual((report['node_id'], report['guild_id']), (a['node_id'], a['guild_id']))
            self.assertEqual(report['auctions'], dict(active_count=1, due_count=1, escrow_g=bid,
                                                      earliest_close_at=top['closes_at']))
            self.assertEqual(report['timers'], dict(active_count=1, due_count=1, active_deposit_g=deposit,
                                                    due_deposit_g=deposit,
                                                    earliest_deadline_at=receipt['deadline_at']))
            work = report['attempt_states'][attempt]
            self.assertEqual((work['state'], work['deadline_at'], work['total_deposit_g']),
                             ('pending_timeout', receipt['deadline_at'], deposit))
            job = report['task_states'][task]
            self.assertEqual((job['state'], job['version'], job['attempt_id']), ('pending_timeout', 1, attempt))

        # Transfer only the published database, never the source WAL, invites or client files.
        restored = self.root / 'replacement'
        restored.mkdir(mode=0o700)
        shutil.copy2(latest / DB_NAME, restored / DB_NAME)

        def check_unsettled(directory):
            before = self.inspect(directory, *options)
            self.assertEqual(before, current | {'as_of': before['as_of']})

        check_unsettled(restored)
        self.assert_resume_required(restored)
        check_unsettled(restored)
        self.start(restored, '--resume-timers')
        self.cli('old', 'me', error='unauthorized')
        self.cli('C', 'join', '', lost, error='invalid_invite')
        self.assertEqual(self.cli('A', 'me')['credential_id'], new)
        self.check_results(a, b, task, attempt, low, high)

        # Only replay after reconciling the recovered state. A second normal
        # startup must not change either resolution event or any ledger entry.
        records = self.records()
        for (who, args), receipt in receipts.items():
            self.assertEqual(self.cli(who, *args), receipt)
        self.stop()
        after = self.inspect(restored, *options)
        self.assertEqual((after['timers']['active_count'], after['auctions']['active_count']), (0, 0))
        self.assertEqual(after['bid_states'], {low: 'outbid', high: 'won'})
        self.assertEqual(after['attempt_states'][attempt]['state'], 'timed_out')
        self.assertEqual(after['task_states'][task]['version'], 2)
        self.start(restored)
        self.assertEqual(self.records(), records)
        check_unsettled(latest)  # the archived copy was never served

    def check_results(self, a, b, task, attempt, low, high):
        for who, member, available, escrow in [('A', a, 500, 700), ('B', b, 730, 0)]:
            me = self.cli(who, 'me')
            for key in ('node_id', 'guild_id', 'member_id'):
                self.assertEqual(me[key], member[key])
            wallet = self.cli(who, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (available, escrow))
        job, = self.cli('A', 'postings')['items']
        self.assertEqual((job['task_id'], job['version'], job['state'], job['reward_g']), (task, 2, 'open', 700))
        work, = self.cli('B', 'attempts')['items']
        self.assertEqual((work['attempt_id'], work['state'], work['forfeit_g']), (attempt, 'timed_out', 200))
        timeout = work['closing_event_id']
        refund, = self.cli('A', 'name-notices')['items']
        notices = self.cli('B', 'name-notices')
        won, = notices['items']
        self.assertEqual((refund['bid_id'], refund['kind'], refund['resolution_event_id']), (low, 'outbid', high))
        award = won['resolution_event_id']
        self.assertEqual((won['bid_id'], won['kind'], won['amount_g']), (high, 'won', 70))
        self.assertEqual((notices['name'], notices['name_lease']['lease_id']), ('星', award))

        def transfers(who, event):
            rows = self.cli(who, 'history', '--event-id', event)['items']
            return [(r['kind'], r['amount_g'], r['reference']) for r in rows]

        for who in ('A', 'B'):
            self.assertEqual(transfers(who, timeout), [('forfeit', 200, attempt)])
        self.assertEqual(transfers('A', high), [('name_refund', 40, low)])
        self.assertEqual(transfers('B', high), [('name_bid', 70, high)])
        self.assertEqual(transfers('A', award), [])
        self.assertEqual(transfers('B', award), [('name_rent', 70, award)])
