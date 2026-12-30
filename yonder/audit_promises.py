"""Independent replay of signed declarations, approvals and ledger movements."""
import json

from . import originals, store
from .audit_checks import require
from .common import deadline_after
from .outages import tick


class PromiseReplay:
    def __init__(self, ledger):
        self.ledger = ledger
        self.work = {}
        self.closed = {}
        self.live = {}
        self.votes = {}
        self.remaining = {}
        self.delivered_at = {}
        self.signers = {}
        self.sources = {}

    def apply(self, event, action, actor, obj, at, data, fingerprint):
        book = self.ledger
        clock = tick(book.db, at)
        if action in ('make-promise', 'back-promise'):
            row = book.db.execute('SELECT * FROM promises WHERE promise_id=?', (obj,)).fetchone()
            require(row and obj == event == data['promise_id'] and row['issuer'] == actor in book.members, 'signature')
            request = json.loads(row['form_input'])
            size = row['statement_bytes']
            stored, = book.db.execute('SELECT sum(length(content)) FROM text_blocks WHERE event_id=?', (obj,)).fetchone()
            require(size == stored, 'signed text length')
            if 'original_id' in request:
                source = book.db.execute('''SELECT u.source_id FROM original_uses u
                    JOIN events e ON e.id=u.source_id LEFT JOIN original_uses s ON s.event_id=e.id
                    WHERE u.event_id=? AND e.actor=? AND u.root_id=coalesce(s.root_id,e.id)''', (obj, actor)).fetchone()
                require(source and source[0] == request['original_id'] and
                        originals.text_digest(book.db, obj) == request.pop('text_digest'), 'signed original')
            else:
                request['statement'], _ = originals.Span(obj, 0, size).render(book.db)
            require(row['clause_revision_id'] == request.get('clause', {}).get('revision_id'), 'clause edition')
            self.signers[obj] = actor
            if action == 'make-promise':
                for key in ('subject_issue_id', 'subject_promise_id', 'space_id'):
                    if row[key] is not None:
                        request['issue_id' if key == 'subject_issue_id' else key] = row[key]
                if row['subject_issue_id'] is not None:
                    issue = book.db.execute('SELECT space_id FROM issues WHERE issue_id=?', (row['subject_issue_id'],)).fetchone()
                    require(issue and issue[0] == row['space_id'], 'issue audience')
                elif row['subject_promise_id'] is not None:
                    subject = book.db.execute('SELECT space_id FROM promises WHERE promise_id=?', (row['subject_promise_id'],)).fetchone()
                    require(subject and subject[0] == row['space_id'], 'promise audience')
                if request.pop('inherited_space', False):
                    require('space_id' in request and ('issue_id' in request or 'subject_promise_id' in request),
                            'inherited audience')
                    del request['space_id']
                self.work[obj] = row['space_id'], None
            else:
                book.restrictions.check_trade(actor, at)
                request.update({k: data[k] for k in ('amount_g', 'duration_seconds', 'reviewer_ids', 'work_id', 'recipient_id')})
                work, amount = data['work_id'], data['amount_g']
                require(work in self.work and self.work[work][0] is None and self.work[work][1] is not False
                        and self.signers[work] == data['recipient_id'] != actor and row['subject_promise_id'] == work
                        and row['space_id'] is None and row['subject_issue_id'] is None, 'beneficiary')
                reviewers = data['reviewer_ids']
                require(reviewers and len(set(reviewers)) == len(reviewers) and set(reviewers) <= book.members, 'reviewers')
                for member in reviewers:
                    self.votes[obj, member] = None
                end = deadline_after(clock, data['duration_seconds'])
                require(data['deadline_at'] == end > clock, 'reservation deadline')
                self.live[obj] = work, amount, end, at
                self.remaining[obj] = len(reviewers)
                source = self.sources[obj] = book.payer(actor, data)
                if source != actor:
                    request['seal_id'] = source
                book.open(obj, 'promise', actor if source == actor else None)
                book.move('reserve', obj, source, obj, amount)
        elif action in ('fulfil-promise', 'withdraw-promise'):
            require(obj in self.work and obj not in self.closed and actor == self.signers[obj], 'delivery signer')
            request = dict(promise_id=obj)
            self.closed[obj] = event
            self.work[obj] = self.work[obj][0], False
            if action == 'fulfil-promise':
                size, = book.db.execute('SELECT delivery_bytes FROM promises WHERE promise_id=?', (obj,)).fetchone()
                self.work[obj] = self.work[obj][0], event
                self.delivered_at[event] = at
                require(fingerprint == originals.stored_digest(book.db, event, request | dict(body=size), 'body'), 'delivery')
                return
        elif action == 'expire-promise':
            work, amount, end, last = self.live.pop(obj)
            require(actor is None and at >= last and clock >= end and data == dict(refund_g=amount), 'refund authority')
            book.move('release', obj, obj, self.sources[obj], amount)
            self.closed[obj] = event
            return
        else:
            request = dict(delivery_id=obj, promise_ids=data['promise_ids'])
            paid = []
            require(obj == data['delivery_id'] and request['promise_ids'], 'approval scope')
            for ref in request['promise_ids']:
                work, amount, end, last = self.live[ref]
                require(last <= at and clock < end and self.work[work][1] == obj and self.delivered_at[obj] <= at
                        and self.votes[ref, actor] is None, 'approval authority')
                self.votes[ref, actor] = event
                self.remaining[ref] -= 1
                if self.remaining[ref]:
                    self.live[ref] = work, amount, end, at
                    continue
                book.move('honour', ref, ref, self.signers[work], amount)
                paid.append(ref)
                del self.live[ref]
                self.closed[ref] = event
            require(data['paid_ids'] == paid, 'approval consequences')
        require(store.request_digest(request) == fingerprint, 'signed promise request')

    def finish(self):
        db = self.ledger.db
        require({r[0]: tuple(r)[1:] for r in db.execute('SELECT * FROM reservations')} == self.live, 'reservations')
        require({(p, m): v for p, m, v in db.execute('SELECT * FROM reviewers')} == self.votes, 'confirmations')
        require(dict(db.execute('SELECT promise_id,completion_id FROM promises')) ==
                {p: self.closed.get(p) for p in self.signers}, 'completion evidence')
