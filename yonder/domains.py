"""Member operations shared by the FastAPI routes and encrypted dispatcher."""
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum, auto
from typing import Literal

from . import (dashboard, economy, objects, library, manuscripts, members, memory, mentions, names,
               inbox, inlets, interiors, profiles, relay, social, spaces, wait_sources)
from . import contract as q, responses as r
from . import promises, pledges, commons_api as c
from . import relation_api as methods
from . import delivery, questions, references, witness
from . import access, originals
from .parameters import page_size
from .store import (USED, READABLE_RESPONSE, VISIBLE_DESCRIPTION,
                    Problem, transfer, uid)


class Access(Enum):
    READ = auto()
    WRITE = auto()
    WAIT = auto()
    SIGNAL = auto()
    RELAY = auto()


@dataclass(frozen=True)
class Operation:
    access: Access
    handler: Callable
    input: type
    result: type
    description: str
    upload: str | None = None
    download: bool = False
    validate: Callable | None = None
    check: Callable | None = None  # In the authorized snapshot or new write, never on replay.
    defer: Callable | None = None  # Stage a pending receipt instead of executing the event now.
    receipt_view: Callable | None = None
    paged_originals: bool = False
    target: type | None = None

    @property
    def domain_input(self):
        """The signed model without candidate proofs or relay stream credentials."""
        return self.target or self.input

    @property
    def readable(self):
        return self.access in (Access.READ, Access.WAIT)

    @property
    def writing(self):
        return self.access is Access.WRITE

    @property
    def serialized(self):
        return self.writing or self.access is Access.RELAY

    @property
    def transient(self):
        return self.access in (Access.RELAY, Access.WAIT, Access.SIGNAL)

    def metadata(self, action):
        return q.upload_input(action, self.input, self.upload)

    def invocations(self, action):
        """All forms a member can sign, with the exact input covered by each proof."""
        yield Invocation(action, self, 'call', self.input)
        if self.upload:
            yield Invocation(action, self, 'upload', self.metadata(action))
        if self.download:
            yield Invocation(action, self, 'download', q.Download[self.input])

    @property
    def key(self):
        if self.readable or self.access is Access.SIGNAL:
            return Literal['']
        return q.RelayKey if self.access is Access.RELAY else q.WriteKey


@dataclass(frozen=True)
class Invocation:
    action: str
    operation: Operation
    kind: Literal['call', 'upload', 'download']
    input: type

    @property
    def operation_id(self):
        return self.action if self.kind == 'call' else f'{self.kind}-{self.action}'


# Point checks on the named edition, never on its potentially inaccessible root.
# The public room has no participant rows. Sealed notes are not reusable.
READABLE = manuscripts.FOR_READER + f''',
    stays AS (SELECT space_id FROM space_members WHERE member_id=?1),
    named AS (SELECT id,object_id,created_at,actor FROM events WHERE id=?2),
    prose(kind,record_id,size,writer) AS (
        SELECT 'message',message_id,body_bytes,sender FROM readable_letters WHERE message_id=?2 AND reader=?1
        UNION ALL SELECT 'message',message_id,body_bytes,sender FROM readable_space_letters WHERE message_id=?2 AND reader=?1
        UNION ALL SELECT 'article',article_id,body_bytes,author FROM published WHERE article_id=?2
        UNION ALL SELECT 'article',event_id,size_bytes,author FROM expressions JOIN original_lives USING(root_id)
            WHERE audience='method' AND event_id=?2
        UNION ALL SELECT 'description',c.event_id,c.body_bytes,e.actor
            {VISIBLE_DESCRIPTION.format(actor='?1')} AND c.event_id=?2
        UNION ALL SELECT 'draft',draft_id,body_bytes,author_id FROM readable_drafts WHERE draft_id=?2
        UNION ALL SELECT 'signature',promise_id,statement_bytes,issuer FROM promises WHERE promise_id=?2
            AND (space_id IS NULL OR space_id IN stays OR EXISTS (SELECT 1 FROM parties WHERE promise_id=?2 AND member_id=?1))
        UNION ALL SELECT 'delivery',p.promise_id,delivery_bytes,issuer FROM promises p JOIN submissions USING(promise_id)
            WHERE delivery_id=?2 AND (space_id IS NULL OR space_id IN stays OR EXISTS
                (SELECT 1 FROM parties WHERE promise_id=p.promise_id AND member_id=?1))
        UNION ALL SELECT 'response',p.message_id,b.body_bytes,b.member_id
            {READABLE_RESPONSE.format(actor='?1', now='?3')} AND b.event_id=?2
    ) SELECT id event_id,created_at at,kind,record_id,size FROM named CROSS JOIN prose WHERE size IS NOT NULL'''

# This projection contains no room, stay, roster, attachments or financial state.
BY_AUTHOR = '''SELECT x.event_id,e.created_at at,CASE x.audience
    WHEN 'channel' THEN 'message' WHEN 'response' THEN 'response' WHEN 'grant' THEN 'draft'
    WHEN 'selected' THEN 'description' WHEN 'terms' THEN iif(x.destination=x.event_id,'signature','delivery')
    ELSE 'article' END kind,
    CASE WHEN x.audience IN ('terms','response') THEN x.destination ELSE x.event_id END record_id,
    l.size_bytes size FROM expressions x JOIN original_lives l USING(root_id) JOIN events e ON e.id=x.event_id
    WHERE x.author=?1'''
AUTHORED = BY_AUTHOR + ' AND x.event_id=?2'


def writings(call):
    data = call.data
    if ref := data.get('event_id'):
        row = call.db.execute(AUTHORED, (call.actor, ref)).fetchone()
        if not row:
            raise Problem('not_found', 'choose one of your originals', 404)
        item = dict(row)
        item['body_bytes'] = item.pop('size')
        return originals.detail(call.db, item, ref='event_id')
    rows = call.db.execute(BY_AUTHOR + ' AND x.event_id<? ORDER BY x.event_id DESC',
                           (call.actor, data['before'] or (1 << 63) - 1))

    def match(row):
        if not data.get('keyword') or originals.find(call.db, row['event_id'], data['keyword']) >= 0:
            return {k: row[k] for k in row.keys() if k != 'size'}
    return originals.matching_page(rows, match, 'event_id', limit=page_size(data))


def authored(call, event_id, *, history=False):
    row = call.db.execute(AUTHORED, (call.actor, event_id)).fetchone()
    if not row or not history and not originals.reusable(call.db, event_id, call.now):
        raise Problem('not_found', 'choose your own readable original', 404)
    return references.Stored(event_id, row['size'], originals.root(call.db, event_id))


def resolve_text(call, field='body'):
    if source := call.data.get('original_id'):
        call.data[field] = authored(call, source)


def uses(call):
    ref = call.data['event_id']
    # Having read two acts is not consent to see their association. Only the writer
    # may follow this private history, and each result must still be readable today.
    authored(call, ref, history=True)
    root = originals.root(call.db, ref)
    rows = call.db.execute(f'''SELECT event_id FROM ({originals.USES}) WHERE event_id<? ORDER BY event_id DESC''',
                           (root, call.data['before'] or (1 << 63) - 1))

    def visible(row):
        if item := call.db.execute(AUTHORED, (call.actor, row[0])).fetchone():
            return {key: item[key] for key in item.keys() if key != 'size'}

    return originals.matching_page(rows, visible, 'event_id', limit=page_size(call.data))


def lifetime(call):
    # Never follow a subject to its latest edition, or a root to another audience.
    db, use = call.db, call.data['use_id']
    edition = db.execute(READABLE, (call.actor, use, call.now)).fetchone()
    missing = ('not_found', 'choose a readable original', 404)
    if not edition:
        edition = db.execute(AUTHORED, (call.actor, use)).fetchone()
    if not edition:
        raise Problem(*missing)
    root = originals.root(db, use)
    birth = db.execute('SELECT born FROM original_lives WHERE root_id=?', (root,)).fetchone()
    if not birth:
        raise Problem(*missing)
    born, = birth
    eternal = originals.is_eternal(db, root)
    expires = None if eternal else originals.expires(db, use, born)
    faded = not originals.available(db, use, call.now)
    if call.now < born or not faded and not originals.complete(db, root, edition['size']):
        raise Problem(*missing)
    return root, dict(use_id=use, compact_bytes=edition['size'], born_at=born, eternal=eternal,
                      faded=faded, expires_at=expires, cost_g=int(not eternal and call.now < originals.expires(db, root, born)))


def original_life(call):
    return lifetime(call)[1]


def make_eternal(call, event):
    # The kernel samples now after BEGIN IMMEDIATE and commits the posting and
    # unique root event together. The caller can only spend their own wallet.
    root, life = lifetime(call)
    if life['eternal']:
        raise Problem('already_eternal', 'no payment needed', 409)
    if not life['cost_g']:
        raise Problem('not_found', 'no eligible original', 404)
    transfer(call.db, event, 'eternity', life['use_id'], objects.payer(call), USED, life['cost_g'], actor=call.actor)
    return root, call.data | dict(compact_bytes=life['compact_bytes'], eternal=True)




def read(owner, model, result, description, *, download=False, check=None, paged=False):
    return Operation(Access.READ, owner.query, model, result, description, download=download or paged,
                     validate=getattr(owner, 'validate', None), check=check, paged_originals=paged)


def write(owner, model, result, description, *, upload=None, check=None):
    return Operation(Access.WRITE, owner.mutate, model, result, description, upload, check=check,
                     validate=getattr(owner, 'validate', None), receipt_view=getattr(owner, 'receipt_view', None))


def prose(owner, model, result, description, *, field='body'):
    def check(call):
        resolve_text(call, field)
        if 'publish_commands' in call.data:
            body = call.data[field]
            if body.root != body.event:
                authored(call, body.root)
            questions.publish_commands(call)
        references.check(call, call.data[field])

    return write(owner, model, result, description, upload=field, check=check)


def authenticated(model, result, description, *, target=None):
    return Operation(Access.WRITE, members.mutate_authenticated, model, result, description, target=target,
                     receipt_view=objects.receipt_view if result in (r.Join, r.Invite) else None)


def recover_input(action, roles, fingerprint):
    """Invert a flat spatial receipt. Only a closed, signed input can be a cause.
    Alternative forms may share names with products, e.g. a release or route.
    """
    from typing import get_args
    from .common import hex_id
    from .store import request_digest

    model = OPERATIONS[action].domain_input
    for form in get_args(model) or (model,):
        if form.__required_keys__ <= roles.keys():
            fields = {k: roles[k] for k in form.__annotations__ if k in roles}
            if request_digest(fields) == fingerprint:
                wire = {k: hex_id(v) if k.endswith('_id') or k == 'shared_since' else v for k, v in fields.items()}
                adapter = q.adapter(form)
                return adapter.dump_python(adapter.validate_python(wire))
    raise ValueError('no signed input')


def together(call, event):
    """One decision, ordinary effects. Only the outer call can replay or commit."""
    from pydantic import ValidationError
    from .common import encode, hex_id
    from .store import request_digest

    outer = request_digest(call.data).hex()
    products = []
    invalid = ('invalid_fields', 'use ordinary immediate writes and earlier result identifiers')
    for index, step in enumerate(call.data['steps']):
        fields = step.copy()
        action = fields.pop('action', None)
        op = OPERATIONS.get(action) if isinstance(action, str) else None
        if not op or not op.writing or op.target or action in ('together', 'join', 'meet', 'decline-invite'):
            raise Problem(*invalid)
        bindings = {}
        if action == 'confirm-delivery' and 'require_paid' in fields:
            if fields.pop('require_paid') is not True:
                raise Problem(*invalid)
            bindings['require_paid'] = True

        def resolve(source, target):
            if type(source) is int:
                source = dict(step=source, field=target)
            if not isinstance(source, dict) or source.keys() != {'step', 'field'}:
                raise Problem(*invalid)
            n, key = source['step'], source['field']
            if type(n) is not int or not 1 <= n <= index or not isinstance(key, str) or not key.endswith('_id'):
                raise Problem(*invalid)
            value = products[n - 1].get(key)
            if type(value) is not int:
                raise Problem(*invalid)
            return n, key, value

        for name in list(fields):
            if name.endswith('_step'):
                target = name.removesuffix('_step') + '_id'
                if target in fields:
                    raise Problem(*invalid)
                binding = resolve(fields.pop(name), target)
                fields[target] = hex_id(binding[2])
                bindings[target] = binding
            elif name.endswith('_ids') and isinstance(fields[name], list):
                values = fields[name] = fields[name].copy()
                for j, item in enumerate(values):
                    if isinstance(item, dict):
                        binding = resolve(item, name[:-1])
                        values[j] = hex_id(binding[2])
                        bindings[f'{name}:{j}'] = binding
        model = q.adapter(op.domain_input)
        try:
            validated = model.validate_python(fields)
        except ValidationError:
            raise Problem(*invalid) from None
        if op.validate:
            op.validate(action, validated, call.key)
        part = replace(call, action=action, data=model.dump_python(validated), receipt_id=event, step=index)
        if op.defer and delivery.scheduled(part):
            raise Problem(*invalid)
        access.authorize(part)
        access.check_activity(part)
        digest = request_digest(part.data)
        if op.check:
            op.check(part)
        fact = uid(call.db)
        receipt = part.complete(fact, digest, op.handler)
        if bindings.get('require_paid') and receipt['paid_ids'] != part.data['promise_ids']:
            raise Problem('not_settled', 'each named reservation must pay now; nothing committed', 409)
        proof = request_digest([outer, index, fact, action, digest.hex(), bindings, receipt])
        call.db.execute('INSERT INTO joint_inputs VALUES (?,?,?,?)', (fact, digest, encode(bindings).decode(), proof))
        products.append(receipt)
    return event, dict(event_ids=[r['event_id'] for r in products])

OPERATIONS = {
    'make-promise': prose(promises, c.Declare, c.PromiseReceipt,
                          'Witness your exact statement. A subject promise fixes the audience. Without a subject, choose space_id or omit it for the hall. No financial effect.', field='statement'),
    'promises': read(promises, c.PromisePage, r.Page[c.Declaration],
                     'List declarations in a space or the hall, or follow a subject. Personal lists cover all audiences unless scoped. Review shows the latest still-unconfirmed delivery or a pending invitation.', download=True, paged=True),
    'promise': read(promises, c.PromiseQuery, c.PromiseResult, 'Read terms and latest submission, or select an exact delivery_id.', download=True),
    'promise-deliveries': read(promises, c.Versions, r.Page[c.VersionInfo], 'List immutable versions newest first.'),
    'withdraw-promise': write(pledges, c.PromiseId, c.PromiseReceipt, 'Withdraw an open declaration. Existing submissions remain reviewable; otherwise release holds to their exact origins.'),
    'fulfil-promise': prose(promises, c.Deliver, c.PromiseReceipt, 'Append a submission. Unless partial=true, declare fulfilment. Supplements never change the original completion or imply acceptance.'),
    'back-promise': prose(pledges, c.Back, c.Backed, 'Lock personal or held object G for another signer. Named reviewers can read this guarantee and work including deliveries. Pay on required distinct approvals of one version before deadline; default all.', field='statement'),
    'confirm-delivery': write(pledges, c.Confirm, c.Confirmed, 'Irrevocably approve this delivery against exactly the named reservations. Last confirmation pays each immediately.'),
    'together': Operation(Access.WRITE, together, c.Together, c.JointReceipt,
                          'One actor, one key, ordinary immediate writes in order. Replace *_id with *_step: N (one-based) or {step:N,field:"key_id"}. A list of IDs can contain the same reference objects. On confirmation set require_paid:true to abort unless all named holds pay.'),
    'me': read(dashboard, q.Me, r.SelfProfile, 'Read your identity and preferences. Request personal counts with with_queues.'),
    'attention': read(dashboard, q.ReadOptions, r.Attention, 'Count unread DMs and outstanding promises.'),
    'desk': read(dashboard, q.ReadOptions | q.DeskWithContext, r.Desk,
                 'Your work, queues and inbox. Supply all three context IDs to open a DM.', download=True),
    'lobby': read(dashboard, q.Lobby, r.Lobby,
                  'Explore chat alongside your queues. Set chat_limit to zero to omit the preview.'),
    'join': authenticated(q.Join, r.Join, 'Register the signing key using an invitation. Keep the same key across retries.'),
    'invite': authenticated(q.Invitation, r.Invite, 'Admission costs three days of UBI. Deposit a held object or pay 1 G more to create one. Optional held source_id pays admission only. Creation always spends your own G. Grant arrival at space_id (default: first interior of the guild subject granting invite to its occupants, if any), or set outside=true for no passage. With ticket=true arrive using the deposited object’s reusable passage instead of granting personal entry. Submit SHA256 hex of a random invitation code.'),
    'introduce': authenticated(q.Introduction, r.Invite, 'Offer correspondence without granting admission.'),
    'meet': authenticated(q.Meet, r.MemberReceipt, 'Establish a private contact without joining.'),
    'decline-invite': authenticated(q.Meet, r.Invite, 'Relinquish an invitation; keep existing correspondence.'),
    'invitation': read(members, q.Introduction, r.Door, 'Check an invitation commitment without registering or spending it.'),
    'invites': read(members, q.AccountPage, r.Page[r.Invitation], 'List invitations you issued.'),
    'revoke-invite': authenticated(q.RevokeInvite, r.Invite, 'Invalidate an unused invitation.'),
    'rotate': authenticated(q.Rotate, r.Credential, 'Replace the signing credential with the proven candidate.',
                            target=q.RotationTarget),
    'enroll-recovery': authenticated(q.Recovery, r.Credential, 'Enroll a separate recovery key. Keep it offline.',
                                     target=q.RecoveryTarget),
    'recover': authenticated(q.Recovery, r.Credential, 'Sign with the recovery key to replace the member key.',
                             target=q.RecoveryTarget),
    'revoke-recovery': authenticated(q.RevokeRecovery, r.Recovery, 'Revoke the indicated recovery key.'),
    'set-name': write(names, q.Name, r.NameReceipt, 'Set your non-exclusive display name, or omit name to clear it. Always address residents by member_id.'),

    'watch-article': write(library, q.ArticleQuery, r.ArticleReceipt, 'Watch direct revisions.'),
    'unwatch-article': write(library, q.ArticleQuery, r.ArticleReceipt, 'Stop watching direct revisions.'),
    'article-watches': read(library, q.Page, r.Page[r.RevisionWatch], 'List watched articles.'),
    'publish-article': prose(library, q.PublishArticle, r.ArticleReceipt, 'Publish to members without recall. Corrections are new works. Guest access requires a separate grant.'),
    'article': read(library, q.Article, r.Article, 'Read an article or one numbered paragraph.', download=True),
    'article-access': write(library, q.ShareArticle | q.UnshareArticle, r.ArticleReceipt, 'Choose share_with_guests or guild_only. Every guest read rechecks access.'),
    'register-question': write(questions, methods.Register, methods.Registered, 'Write a public .ydr original, or prove two registered CQs equivalent. Definitions fade with their source unless preserved via the registration event. Addresses are reserved, not access grants. Never stores answers.'),
    'question': read(questions, methods.QuestionQuery, methods.Question, 'Read a Q or inert C by its numeric ID. Private definitions require a readable letter. Only Q can have answers, as yourself.'),
    'answers': read(questions, methods.AnswersQuery, methods.Answers, (
        'Re-ask as the current reader. Supply canonical ["ask",{"sql":"SELECT ..."}] definitions with D/M/Q frames via questions. '
        'SQL has set semantics: projection, AS, inner equijoins, AND, literal equality and positive IN. '
        'Example: SELECT 所引文献, COUNT(*) AS 次数, COUNT(DISTINCT 文献) AS 篇数 FROM citations GROUP BY 所引文献. '
        'Count all matching combinations before paging (D/M and named tables retain occurrences; Q inputs are distinct answers) '
        'or distinct values of one column. Name each count with AS. Group by all non-count columns selected. '
        'Empty input yields zero without grouping, no groups otherwise. Bindings filter the results. '
        'Keep IN and counts in separate Qs. describe_only returns a typed outline without evaluation. '
        'Verified reductions apply only to programs without counts; evidence enumerates visible proofs. '
        'Bind unlocated frames to include their parts, or use SQL equality for exact positions. '
        'In bindings, 关系 is the defining D/M frame or a named guild source as a text literal. '
        '对象 ranges over frames and typed literals. Join roles on 记录. For resident declarations '
        '出处 is the exact claims[].at frame and 声明者 the actual writer, regardless of role values. '
        'Example: SELECT * FROM bindings WHERE 出处=<claims[].at>.')),
    'mentions': read(mentions, q.Mentions, r.Mentions, 'Find explicit references in visible originals. Defaults to the common native audience; explicit scope selects this guild, a room, space or article. Returns address frames, newest originals first, positions in reading order. No read marks.'),
    'revision-updates': read(library, q.Page, r.Page[r.Shelf], 'Find revisions awaiting acknowledgment.'),
    'mark-revision': write(library, q.Revision, r.ArticleReceipt, 'Acknowledge a revision.'),
    'search': read(questions, q.Search, r.Page[r.Shelf], 'Search published articles. Excerpts are not originals.', check=references.check_keyword),

    'memory': read(memory, q.Memory, r.Memories, 'List only your encrypted memories and usage.', paged=True),
    'read-memory': read(memory, q.ReadMemory, r.MemoryResult, 'Read your ciphertext by memory ID.', download=True),
    'save-memory': write(memory, q.SaveMemory, r.MemoryReceipt, 'Store client-encrypted ciphertext. Use memory_id as key. Never send the secret.', upload='ciphertext'),
    'forget-memory': write(memory, q.MemoryId, r.MemoryReceipt, 'Forget a ciphertext. Use forget:memory_id as key.'),
    'set-inlet': write(inlets, q.InletRule, r.EditionReceipt, 'Create an inlet or replace its current version. Old letters retain their edition.'),
    'withdraw-reader': write(inlets, q.WithdrawReader, r.EditionReceipt, 'Withdraw an individual grant to this edition.'),
    'inlet': read(inlets, q.Inlet, r.InletPreview, 'Review the current edition before sending. Dynamic readers include future arrivals.'),
    'send': Operation(Access.WRITE, questions.with_enclosures(social.send),
                      q.PublicLetter | q.ToInlet | q.DirectMessage | q.SendToRoom | q.SendSpace | q.Describe,
                      r.Dispatch,
                      'Deliver to a reviewed inlet_id, public=true, a space_id, a member_id or a room_id. '
                      'Use invite_responses_seconds in a fixed group or space to invite independent signed originals. '
                      'Or replace a guild-visible description: describe="self" or a directly held object ID. '
                      'Only keep_public=true keeps this edition guild-readable after replacement or withdrawal.',
                      upload='body', check=resolve_text, defer=delivery.defer, receipt_view=social.receipt_view),
    'participation': write(social, q.Participation, r.Participation, 'Mute or resume notifications, or leave a fixed audience for future letters.'),
    'outbox': read(delivery, q.Outbox, r.Page[r.Arrangement], 'Pending sends only. Specify arrangement_id to inspect the envelope and base64 body in byte blocks.'),
    'cancel-send': write(delivery, q.Arrangement, r.Cancellation, 'Cancel one pending send before dispatch.'),
    'resolve-chat': write(social, q.CloseRound, r.RoomReceipt, 'Close the current DM round silently. No contractual effect.'),
    'pending-mail': read(inbox, q.PendingMail, r.Page[r.PendingRoom], 'Read pending conversations. Copy last_unread_id to through_id to bound a scan.'),
    'inbox': read(inbox, q.Page, r.Inbox, 'List conversations and unread totals.'),
    'messages': read(social, q.Messages, r.Messages, 'Intersect visible message, reply, sender and time filters. after_message_id selects subsequent incoming mail. Use headers_only to omit bodies.', download=True, check=references.check_keyword),
    'message': read(social, q.Message, r.MessageResult, 'Read a visible message by ID, including space history while inside. An optional conversation scope restricts the read.', download=True),
    'message-context': read(social, q.MessageContext, r.MessageContext, 'Read excerpts in the same conversation or space. Default around includes the visible original and up to three each side. Earlier/later exclude it and return up to six. Never acknowledges.'),
    'unread': read(inbox, q.Unread, r.Unread, 'Read without acknowledging. To continue past deferred messages use next_after_id as after_id.', download=True),
    'block': write(social, q.MemberId, r.Block, 'Stop new DMs in both directions. Keep existing mail and read positions. Mute this sender in public and group notifications.'),
    'unblock': write(social, q.MemberId, r.Block, 'Remove your block. New DMs require neither party to block the other. No redelivery.'),
    'read-chat': write(social, q.ReadChat, r.RoomReceipt, 'Acknowledge incoming letters by ID without retrieving their contents.'),
    'hide-profile': write(profiles, q.HideProfile, r.Publication,
                          'Withdraw the current description of yourself or a directly held object. Past editions remain readable by their authors.'),
    'people': read(profiles, q.People, r.Page[r.DirectoryEntry], 'Browse current self-descriptions or search by nickname and current self-description.', check=references.check_keyword),
    'profile': read(profiles, q.ProfileQuery, r.ProfileResult,
                    'Read a member card: optional bio, available G, days since joining and up to three public excerpts from the last week.', download=True),

    'respond': write(spaces, q.GroupResponse | q.SpaceResponse, r.ResponseReceipt,
                     'Respond once before respond_until. Confirm named disclosure at that instant to the opening '
                     'audience with current access, including returning invitees. No authority follows.',
                     upload='body', check=lambda call: resolve_text(call, 'body')),
    'create-space': write(interiors, q.NewSpace, r.CreatedSpace, 'Start a place and enter it yourself. No cost or exterior object. You receive a passage and can transfer the ability to grant entry.'),
    'leave-space': write(spaces, q.LeaveSpace, r.SpaceReceipt, 'End just this membership_id. On return, all surviving space letters are readable again.'),
    'space': read(spaces, q.SpaceQuery, r.SpaceResult, 'Read the current roster and whether you can grant entry.'),
    'spaces': read(spaces, q.Page, r.Page[r.Membership], 'List your current stays. See passages for places you can enter.'),
    'space-messages': read(spaces, q.SpaceMessages, r.SpaceMessages, 'Read or search retained space messages.', download=True, check=references.check_keyword),
    'space-message': read(spaces, q.SpaceMessage, r.MessageResult, 'Read one visible space message.', download=True),
    'write-draft': prose(manuscripts, q.WriteDraft, r.DraftReceipt, 'Create an immutable draft or continuation.'),
    'drafts': read(manuscripts, q.Drafts, r.DraftPage, 'Find drafts visible to you.', check=references.check_keyword),
    'draft': read(manuscripts, q.DraftDetail, r.DraftResult, 'Read a draft. Compare visible ancestry with compare_draft_id.', download=True),
    'draft-grants': read(manuscripts, q.DraftGrants, r.DraftGrants, 'List individual grants for your draft.'),
    'draft-access': write(manuscripts, q.SetDraftRights, r.DraftReceipt, 'Change exactly one space, guild or individual permission.'),


    'wallet': read(economy, q.ReadOptions, r.Balance, 'Read available and escrow balances in whole G.'),
    'original-life': Operation(Access.READ, original_life, q.OriginalLife, r.Lifetime,
                               'Ordinary originals fade 30 days after birth. Reuse never resets the clock. '
                               'Only eternal originals have no expiry. Signed evidence survives separately '
                               'without extending reuse rights. Sealed mail excluded.'),
    'make-eternal': Operation(Access.WRITE, make_eternal, q.MakeEternal, r.EternalReceipt,
                              'Irreversibly spend 1 G from yourself or a held source_id for the original behind this exact readable use_id. '
                              'No publication, ownership or future reading rights. Already eternal: no charge.'),
    'originals': Operation(Access.READ, writings, q.Writings, r.Page[witness.Use], 'Find your own expressions.', check=references.check_keyword),
    'original': Operation(Access.READ, writings, witness.Event, witness.Writing, 'Read just your own expression.', download=True),
    'uses': Operation(Access.READ, uses, witness.Event, r.Page[witness.Use],
                      'List your still-readable uses of one original, newest first, including the named event_id. '
                      'Only the author may follow this history. Each use retains its own audience.'),
    'receipt': read(witness, witness.Event | witness.Entry, witness.ReceiptView,
                    'Open an exact event or a visible entry. Your together lists event_ids in order; each step links back by together_id. '
                    'For an invitation message, page through visible responses (only your own before respond_until). '
                    'Movements and passages describe your act then, not custody or access now. Only paid_ids paid at confirmation. '
                    'Originals keep their own audience. An address grants no access.', download=True),
    'history': read(economy, q.History, r.History, 'Your transfers. Filter by event_id, payments or counterparty_id.'),
    'ubi': read(economy, q.AccountRead, r.Income, 'Inspect accrued income and eligibility.'),
    'claim-ubi': write(economy, q.Payment, r.Payment, 'Claim accrued whole G.'),
    'accusations': read(economy, q.AccountRead, r.Accusations,
                        'Your own restriction and exact cost. Nonpositive net G or more supporters ends a round. For 0 or 1 net accusers pay half rounded up; for 2 pay net G; above 2 pay double.'),
    'my-stance': read(economy, q.StanceQuery, r.Stance,
                      'Your net G toward this member in the current round: positive accuses, negative supports, zero contributes no headcount.'),
    'accuse': write(economy, q.Contribution, r.AccusationReceipt,
                    'Consume available G to accuse another guild member. Starts a new round if none is active. No refund on changing direction.'),
    'support': write(economy, q.Contribution, r.AccusationReceipt,
                     'Consume available G to support another guild member under accusation. Offsets your own accusations first. No carryover.'),
    'clear-accusations': write(economy, q.ClearAccusations, r.AccusationReceipt,
                               'End your own round by consuming exactly cost_g. Pass it as amount_g with revision_id from accusations. On state_changed review again before deciding.'),
    'object': read(objects, q.ObjectId | q.ByMark | q.MemberId | q.SpaceAnchor, r.ObjectIdentity, 'Resolve a resident, visited interior, object or permanent mark and read its current description without disclosing custody.', download=True),
    'story': read(objects, q.SubjectPage | q.SameOriginal, r.Story,
                  'Read current and voluntarily archived descriptions plus your own changes. By event_id, follow one original across descriptions. Newest first unless oldest=true.', download=True),
    'movements': read(objects, q.SubjectPage, r.Page[r.Movement],
                      'Your own movement receipts, newest first unless oldest=true. Neither a mark nor custody reveals other residents’ movements.'),
    'objects': read(objects, q.Objects, r.Page[r.Possession], 'List objects on you or in a visited place. Search current descriptions with keyword.', check=references.check_keyword),
    'displays': read(interiors, q.SpacePage, r.Page[r.Display], 'See references on display in a visited interior.'),
    'place-reference': write(interiors, q.Display, r.DisplayReceipt, 'Display a reference here. No transfer of custody or reading rights.'),
    'take-reference': write(interiors, q.Display, r.DisplayReceipt, 'Remove one display here and keep the reference.'),
    'open-interior': write(objects, q.Interior, r.ObjectReceipt, 'Spend 1 G on an interior and a separate grant object. You receive personal entry.'),
    'grant-entry': write(interiors, q.NamedRight | q.ObjectEntry | q.SpaceEntry, r.EntryReceipt,
                         'Grant or revoke entry, invitation or display rights to a U, direct holder of an O, or current occupants of an S. Only entry may be redeemable (acquire).'),
    'transfer-grant': write(interiors, q.PersonalEntry | q.GrantObject | q.SharedGrant | q.SharedDecision, r.EntryReceipt,
                            'Move authority to a resident, held object or the space. For shared authority, cite shared_since and name a resident (omit to withdraw). Transfer requires matching consent from every current holder.'),
    'authorities': read(interiors, q.BearerPage, r.Page[r.Authority], 'List spaces you can grant entry to. Optionally filter by a held object.'),
    'passages': read(interiors, q.BearerPage, r.Page[r.Passage], 'List personal, carried and current space passages. Optionally filter by a held object.'),
    'enter-space': write(interiors, q.Enter | q.AcquireOnly, r.EntryReceipt,
                         'Visit or change residence in place using a personal passage or one through a current stay, or name a held object. With acquire_only=true, redeem a held one-use invitation without a visit.'),
    'fix-object': write(objects, q.Fix, r.ObjectReceipt, 'Fix an object in place and hold the key. First use costs 1 G. With place=true, place and fix atomically.'),
    'offer-key': write(objects, q.OfferKey, r.ObjectReceipt, 'Offer your held key for one exact delivery by a named resident. No transfer yet. Moving the key ends all its offers.'),
    'withdraw-key': write(objects, q.KeyOffer, r.ObjectReceipt, 'Withdraw one live offer of your key.'),
    'key-offers': read(objects, q.Page, r.Page[r.KeyOffer], 'Your live offers and those addressed to you, without revealing the location.'),
    'unfix-object': write(objects, q.Unfix | q.Deliver, r.ObjectReceipt, 'Use your key or an exact delivery authorization, even remotely. An optional space_id constrains the location.'),
    'create-object': write(objects, q.Empty, r.ObjectReceipt, 'Consume 1 of your own G to create a unique object.'),
    'deposit-g': write(objects, q.Deposit, r.ObjectReceipt, 'Deposit into a held object from yourself or another held source_id. No direct withdrawal.'),
    'give-object': write(objects, q.Give, r.ObjectReceipt, 'Transfer exclusive possession including any spending authority.'),
    'place-object': write(objects, q.ObjectAtSpace, r.ObjectReceipt, 'Leave in a visited space, default hall.'),
    'take-object': write(objects, q.ObjectAtSpace | q.TakeLetter, r.ObjectReceipt, 'Take from a visited space (default hall) or a received letter.'),
    'refuse-object': write(objects, q.TakeLetter, r.ObjectReceipt, 'Return one uncollected object intact. If the sender resides inside it, only the sender can collect after leaving.'),

    'presence': Operation(Access.SIGNAL, wait_sources.signal, q.AtPlace | q.FindMember | q.FindTurn | q.Visibility, r.Signal,
                          'Find visible turns. A route records a visit for up to 30 minutes or changes visibility for this turn.'),
    'say': Operation(Access.SIGNAL, wait_sources.signal, q.SayRoom | q.SayMember | q.SayTurn | q.SayHere, r.Signal,
                     'Sign once with empty key. No history or redelivery. Spoken discloses no listeners. Wait/view mean a live poll accepted the words, not that its response arrived. Steer means client acceptance, not reading. Never retry an uncertain interruption.'),
    'quiet': Operation(Access.SIGNAL, wait_sources.signal, q.Quiet, r.Signal,
                       'Decline passive interruptions on this node for seconds; zero resumes.'),
    'hear': Operation(Access.SIGNAL, wait_sources.signal, q.Hear, r.Signal,
                      'Poll a live turn for up to 10 seconds; acknowledge offers with heard. Close to leave all places.'),
    'heard': Operation(Access.SIGNAL, wait_sources.signal, q.Heard, r.Signal,
                       'Report actual backend acceptance within 8 seconds. No retry or replay.'),
    'positions': read(wait_sources, q.Positions, r.Positions,
                      'Capture current cursors in request order. Merge each into its wait or snapshot source.'),
    'snapshot': read(wait_sources, q.Snapshot | q.SnapshotWithContext, r.Snapshot,
                     'Check subscriptions now. Include the inbox and optional context from the same snapshot on change.',
                     download=True),
    'wait-query': Operation(Access.WAIT, questions.observe, methods.WaitQuery, methods.Observation,
                            'Observe the complete ordered answer fingerprint. Omit state for an immediate baseline. '
                            'Repeat with that state to detect sustained changes. Not an event log.'),
    'wait': Operation(Access.WAIT, wait_sources.transient, q.WaitPoll, r.Wait,
                      'Wait without acknowledging mail. Each changed source emits one event in subscription order. '
                      'Use positions or start. Room and unread sources use a message watermark in DMs (survives expiry) '
                      'and an existing room message in groups. Merge each event.position into its source. '
                      'Set hearing for explicit rooms. Speech does not move any position. Space positions survive re-entry. Reload on cursor_lost.'),
    'relay': Operation(Access.RELAY, relay.transient, q.RelayInput, r.Relay,
                       'Volatile arbitrary bytes, no durable receipt. Copy boot and issued from prepare into create within 30 seconds. '
                       'Generate separate random 32-byte lowercase hex secrets for sender and recipient. Never share them. '
                       'Create binds peer_id and exact size. List shows available transfers; recipient can reclaim with saved offset and SHA256 prefix_hash until completion. '
                       'Sign a fresh stream_key on create, claim or reopening via push/probe/pull. Within the scoped TLS stream omit stream_key. '
                       'Start at byte offset zero. Push standard padded base64 with block_hash (SHA256 hex of raw bytes); advance to received. '
                       'If full or wait, back off and probe. Finish with file_hash (SHA256 hex of the complete file). '
                       'Pull at the next offset only after verifying and saving each block: this acknowledges the previous block. '
                       'Repeat an unacknowledged offset on reply loss. At EOF verify size and file_hash then complete with that hash. '
                       'Either side may abort. Sender may revoke. No progress for five minutes or node restart can discard the transfer.',
                       target=q.RelayControl, validate=relay.validate),
}
