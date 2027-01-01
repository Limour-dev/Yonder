"""Independent replay of signed declarations, approvals and ledger movements."""

from . import originals, store
from .audit_checks import require, reused
from .common import deadline_after
from .outages import tick


class PromiseReplay:
    def __init__(self, ledger):
        self.ledger = ledger
        self.work = {}
        self.closed = {}
        self.live = {}
        self.votes = {}
        self.nominees = set()
        self.threshold = {}
        self.counts = {}
        self.deliveries = {}
        self.withdrawn = set()
        self.signers = {}
        self.sources = {}

    def apply(self, event, action, actor, obj, at, data, fingerprint):
        book = self.ledger
        clock = tick(book.db, at)
        if action in ('make-promise', 'back-promise', 'fulfil-promise'):
            root = originals.root(book.db, event)
            life = book.db.execute('SELECT state FROM original_lives WHERE root_id=?', (root,)).fetchone()
            require(life, 'signature root')
            faded = life[0] in ('clearing', 'gone')
        if action in ('make-promise', 'back-promise'):
            row = book.db.execute('SELECT * FROM promises WHERE promise_id=?', (obj,)).fetchone()
            require(row and obj == event == data['promise_id'] and row['issuer'] == actor in book.members, 'signature')
            size = row['statement_bytes']
            if row['text_digest'] is not None:
                request = dict(original_id=reused(book.db, event, actor, size, row['text_digest']))
            else:
                request = dict(statement=size)
            self.signers[obj] = actor
            if row['space_id'] is not None:
                book.interiors.inside(actor, row['space_id'])
            if action == 'make-promise':
                for key in ('subject_promise_id', 'space_id'):
                    if row[key] is not None:
                        request[key] = row[key]
                if row['subject_promise_id'] is not None:
                    subject = book.db.execute('SELECT space_id FROM promises WHERE promise_id=?', (row['subject_promise_id'],)).fetchone()
                    require(subject and subject[0] == row['space_id'], 'promise audience')
                if row['inherited_space']:
                    require('space_id' in request and 'subject_promise_id' in request,
                            'inherited audience')
                    del request['space_id']
                self.work[obj] = row['space_id']
            else:
                request.update({k: data[k] for k in ('amount_g', 'duration_seconds', 'reviewer_ids', 'work_id', 'recipient_id')})
                work, amount = data['work_id'], data['amount_g']
                require(work in self.work and work not in self.withdrawn and self.work[work] == row['space_id']
                        and self.signers[work] == data['recipient_id'] != actor and row['subject_promise_id'] == work
                        and bool(row['inherited_space']) == (row['space_id'] is not None), 'beneficiary')
                reviewers = data['reviewer_ids']
                require(reviewers and len(set(reviewers)) == len(reviewers) and set(reviewers) <= book.members, 'reviewers')
                self.nominees.update((obj, m) for m in reviewers)
                if 'required' in data:
                    request['required'] = data['required']
                n = self.threshold[obj] = data.get('required', len(reviewers))
                require(type(n) is int and 1 <= n <= len(reviewers), 'review threshold')
                end = deadline_after(clock, data['duration_seconds'])
                require(data['deadline_at'] == end > clock, 'reservation deadline')
                self.live[obj] = work, amount, end, at
                source = self.sources[obj] = book.payer(actor, data)
                if source != actor:
                    request['source_id'] = source
                book.move('reserve', obj, source, obj, amount)
        elif action in ('fulfil-promise', 'withdraw-promise'):
            require(obj in self.work and obj not in self.withdrawn and actor == self.signers[obj]
                    and data['promise_id'] == obj, 'delivery signer')
            request = dict(promise_id=obj)
            if action == 'withdraw-promise':
                require(obj not in self.closed, 'already completed')
                self.withdrawn.add(obj)
                self.closed[obj] = event
                if not any(work == obj for work, _, _ in self.deliveries.values()):
                    for ref in sorted(k for k, v in self.live.items() if v[0] == obj):
                        _, amount, _, _ = self.live.pop(ref)
                        book.move('release', ref, ref, self.sources[ref], amount)
                        self.closed[ref] = event
            else:
                size, = book.db.execute('SELECT delivery_bytes FROM submissions WHERE delivery_id=?', (event,)).fetchone()
                self.deliveries[event] = obj, at, size
                if data.get('partial'):
                    request['partial'] = True
                else:
                    self.closed.setdefault(obj, event)
                if 'text_digest' in data:
                    request['original_id'] = reused(book.db, event, actor, size, data['text_digest'])
                else:
                    request['body'] = size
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
                delivered, sent, _ = self.deliveries[obj]
                require(last <= at and clock < end and delivered == work and sent <= at
                        and (ref, actor) in self.nominees and (ref, obj, actor) not in self.votes, 'approval authority')
                self.votes[ref, obj, actor] = event
                count = self.counts[ref, obj] = self.counts.get((ref, obj), 0) + 1
                if count < self.threshold[ref]:
                    self.live[ref] = work, amount, end, at
                    continue
                book.move('honour', ref, ref, self.signers[work], amount)
                paid.append(ref)
                del self.live[ref]
                self.closed[ref] = event
            require(data['paid_ids'] == paid, 'approval consequences')
        field = 'body' if 'body' in request else 'statement' if 'statement' in request else None
        if action in ('make-promise', 'back-promise', 'fulfil-promise'):
            proof = book.db.execute('SELECT proof FROM expressions WHERE event_id=?', (event,)).fetchone()
            require(proof and proof[0] == store.request_digest([event, fingerprint.hex(), request]), 'signature proof')
            if faded and field:
                return
        actual = originals.stored_digest(book.db, event, request, field) if field else store.request_digest(request)
        require(actual == fingerprint, 'signed promise request')

    def finish(self):
        db = self.ledger.db
        expected = {v: (*terms, self.sources[v], self.signers[terms[0]]) for v, terms in self.live.items()}
        require({r[0]: tuple(r)[1:] for r in db.execute('SELECT * FROM commitments')} == expected, 'commitments')
        require(set(map(tuple, db.execute('SELECT * FROM consents'))) == self.nominees, 'nominations')
        require({(p, d, m): v for p, m, d, v in db.execute('SELECT * FROM approvals')} == self.votes, 'confirmations')
        require({d: (p, n) for d, p, n in db.execute('SELECT * FROM submissions')} ==
                {d: (p, n) for d, (p, _, n) in self.deliveries.items()}, 'submission history')
        require(dict(db.execute('SELECT promise_id,completion_id FROM promises')) ==
                {p: self.closed.get(p) for p in self.signers}, 'completion evidence')
