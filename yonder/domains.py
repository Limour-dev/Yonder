"""Member operations shared by the FastAPI routes and encrypted dispatcher."""
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum, auto
from typing import Annotated, Literal

from pydantic import Field

from . import (dashboard, economy, fund, library, manuscripts, members, memory, mentions, names,
               inbox, interiors, polls, profiles, relay, social, spaces, wait_sources)
from . import contract as q, responses as r
from . import notices, clauses, promises, pledges, commons_api as c
from . import relations, relation_api as k
from . import delivery, questions, references, witness
from . import access, originals
from .parameters import page_size
from .store import (CONSUMED, PUBLIC_ROOM, READABLE_RESPONSE, VISIBLE_DESCRIPTION,
                    Problem, request_digest, transfer, uid)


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
# The public room has no participant rows. main.letters excludes temporary and sealed mail.
READABLE = manuscripts.FOR_READER + f''',
    boards AS (SELECT space_id FROM space_members WHERE member_id=?1),
    named AS (SELECT id,object_id,created_at,actor FROM events WHERE id=?2),
    prose(kind,record_id,size,writer) AS (
        SELECT 'message',message_id,body_bytes,sender FROM main.letters WHERE message_id=?2
            AND (room_id={PUBLIC_ROOM} OR EXISTS (SELECT 1 FROM participants p
                 WHERE p.room_id=letters.room_id AND member_id=?1))
        UNION ALL SELECT 'message',message_id,body_bytes,sender FROM discussion WHERE message_id=?2 AND reader=?1
        UNION ALL SELECT 'article',article_id,body_bytes,author FROM articles WHERE article_id=?2
        UNION ALL SELECT 'description',c.event_id,c.body_bytes,e.actor
            {VISIBLE_DESCRIPTION.format(actor='?1')} AND c.event_id=?2
        UNION ALL SELECT 'draft',draft_id,body_bytes,author_id FROM readable_drafts WHERE draft_id=?2
        UNION ALL SELECT 'issue',issue_id,body_bytes,author FROM issues WHERE issue_id=(SELECT object_id FROM named)
            AND revision_id=?2 AND (space_id IS NULL OR space_id IN boards)
        UNION ALL SELECT 'signature',promise_id,statement_bytes,issuer FROM promises WHERE promise_id=?2
            AND (space_id IS NULL OR space_id IN boards)
        UNION ALL SELECT 'delivery',promise_id,delivery_bytes,issuer FROM promises WHERE promise_id=(SELECT object_id FROM named)
            AND completion_id=?2 AND (space_id IS NULL OR space_id IN boards)
        UNION ALL SELECT 'poll',poll_id,body_bytes,proposer_id FROM poll_seats WHERE poll_id=?2 AND reader=?1
        UNION ALL SELECT 'vote',b.poll_id,b.body_bytes,b.member_id FROM poll_votes b JOIN poll_seats p USING(poll_id)
            WHERE b.event_id=?2 AND p.reader=?1 AND {READABLE_RESPONSE.format(now='?3')}
    ) SELECT id event_id,created_at at,kind,record_id,size FROM named CROSS JOIN prose WHERE size IS NOT NULL'''
AUTHORED = READABLE + ' AND actor=?1 AND writer=?1'


def authored(call, event_id, *, history=False):
    row = call.db.execute(AUTHORED, (call.actor, event_id, call.now)).fetchone()
    if not row or not history and not originals.available(call.db, event_id, call.now):
        raise Problem('not_found', 'choose your own readable persistent original', 404)
    return references.Stored(event_id, row['size'], originals.root(call.db, event_id))


def resolve_text(call, field):
    if source := call.data.get('original_id'):
        call.data[field] = authored(call, source)


def uses(call):
    ref = call.data['event_id']
    # Having read two acts is not consent to see their association. Only the writer
    # may follow this private history, and each result must still be readable today.
    authored(call, ref, history=True)
    root = originals.root(call.db, ref)
    rows = call.db.execute(f'''SELECT event_id FROM ({originals.USES}) WHERE event_id<? ORDER BY event_id DESC''',
                           (root, root, call.data['before'] or (1 << 63) - 1))

    def visible(row):
        if item := call.db.execute(AUTHORED, (call.actor, row[0], call.now)).fetchone():
            return {key: item[key] for key in item.keys() if key != 'size'}

    return originals.matching_page(rows, visible, 'event_id', limit=page_size(call.data))


def lifetime(call):
    # Never follow a subject to its latest edition, or a root to another audience.
    db, use = call.db, call.data['use_id']
    edition = db.execute(READABLE, (call.actor, use, call.now)).fetchone()
    missing = ('not_found', 'choose a readable persistent original', 404)
    if not edition:
        raise Problem(*missing)
    root = originals.root(db, use)
    born, = db.execute('SELECT created_at FROM events WHERE id=?', (root,)).fetchone()
    eternal = originals.is_eternal(db, root)
    tracked = db.execute('SELECT 1 FROM original_lives WHERE root_id=?', (root,)).fetchone()
    expires = originals.expiry(born) if tracked and not eternal else None
    faded = not originals.available(db, use, call.now)
    if call.now < born or not faded and not originals.complete(db, root, edition['size']):
        raise Problem(*missing)
    return root, dict(use_id=use, compact_bytes=edition['size'], born_at=born, eternal=eternal,
                      faded=faded, expires_at=expires, cost_g=int(bool(expires) and not faded))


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
    transfer(call.db, event, 'eternity', life['use_id'], call.actor, CONSUMED, life['cost_g'])
    return root, dict(use_id=life['use_id'], cost_g=life['cost_g'], compact_bytes=life['compact_bytes'], eternal=True)


def check_dispatch(call):
    delivery.check_epoch(call)
    resolve_text(call, 'body')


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
        if field in call.data:  # A vote need not give a reason.
            references.check(call, call.data[field])
        for blank in call.data.get('fields', ()):
            references.check(call, blank['value'])

    return write(owner, model, result, description, upload='body' if field == 'body' else None, check=check)


def authenticated(model, result, description, *, target=None):
    return Operation(Access.WRITE, members.mutate_authenticated, model, result, description, target=target,
                     receipt_view=fund.receipt_view if result in (r.Join, r.Invite) else None)


def together(call, event):
    """One decision, ordinary effects. Only the outer call can replay or commit."""
    ids = []
    for step in call.data['steps']:
        fields = step.copy()
        action = fields.pop('action')
        op = OPERATIONS[action]
        # '@' is outside the public key alphabet. Never adopt a prior separate act.
        part = replace(call, action=action, data=fields, key=f'@{event}:{len(ids)}')
        access.authorize(part)
        access.check_activity(part)
        if op.check:
            op.check(part)
        receipt = part.complete(uid(call.db), request_digest(fields), op.handler)
        if action == 'confirm-delivery' and receipt['paid_ids'] != fields['promise_ids']:
            raise Problem('not_settled', 'each named reservation must pay now; nothing committed', 409)
        ids.append(receipt['event_id'])
    return event, dict(event_ids=ids)


OPERATIONS = {
    'issues': read(notices, c.IssuePage, r.Page[r.Notice], 'Open notices, or closed=true. Omit space_id for the hall. Space boards include earlier notices for all current members.'),
    'issue': read(notices, c.IssueQuery, c.IssueDetail, 'Read a notice. Closing does not settle a promise.', download=True),
    'post-issue': prose(notices, c.NewIssue, c.IssueReceipt, 'Post an immutable notice in the hall or on a space board visible to present and future members.'),
    'close-issue': write(notices, c.IssueId, c.IssueReceipt, 'Close your notice permanently without changing any promises.'),
    'clauses': read(clauses, q.Page, r.Page[c.Clause], 'Browse reusable declaration forms.'),
    'clause': read(clauses, c.ClauseQuery, c.ClauseResult, 'Read a form and its current revision.'),
    'create-clause': write(clauses, c.Compose, c.ClauseReceipt, 'Publish a form with {named} blanks. Optional backing fixes any subset of amount, service duration and unanimous reviewers for back-promise. Publishing never reserves funds.'),
    'edit-clause': write(clauses, c.Amend, c.ClauseReceipt, 'Edit your form; signed text and copies stay unchanged.'),
    'delete-clause': write(clauses, c.Edition, c.ClauseReceipt, 'Retire your form without revoking signatures.'),
    'fill-clause': read(clauses, c.Fill, c.Rendering, 'Fill any subset of blanks. Preview the statement and any backing separately. Copy both to specialize. Signing a backing form requires back-promise with all terms explicit.'),
    'make-promise': prose(promises, c.Declare, c.PromiseReceipt,
                          'Witness your exact statement. An issue or promise fixes the audience. Without a subject, choose space_id or omit it for the hall. No financial effect.', field='statement'),
    'promises': read(promises, c.PromisePage | c.OwnSignatures, r.Page[c.Declaration],
                     'List declarations on the subject’s board, or the hall by default. All supplied scopes must agree. For your signatures across all current boards, use personal=issued with include_spaces=true. '
                     'Beneficiary includes completed guarantees. Review lists unconfirmed invitations until withdrawal or deadline. '
                     'Set outstanding=true to omit completed declarations.', download=True, paged=True),
    'promise': read(promises, c.PromiseQuery, c.PromiseResult, 'Read signed text, financial guarantees and any delivery.', download=True),
    'attach-promise': write(promises, c.Link, c.PromiseReceipt, 'Display your promise on an issue with the same audience.'),
    'detach-promise': write(promises, c.Link, c.PromiseReceipt, 'Remove only the display link.'),
    'withdraw-promise': write(promises, c.PromiseId, c.PromiseReceipt, 'Withdraw your open personal declaration, never a protected reservation.'),
    'fulfil-promise': prose(promises, c.Deliver, c.PromiseReceipt, 'Declare fulfilment with one immutable delivery. This is not approval.'),
    'back-promise': prose(pledges, c.Back, c.Backed, 'Reserve available G from your wallet or a held seal for a public promise by recipient_id. Pay only on unanimous explicit confirmation before the service deadline, otherwise refund. Sign new text or your own persistent original. No duty imposed on reviewers.', field='statement'),
    'confirm-delivery': write(pledges, c.Confirm, c.Confirmed, 'Irrevocably approve this delivery against exactly the named reservations. Last confirmation pays each immediately.'),
    'together': Operation(Access.WRITE, together, c.Together, c.JointReceipt,
                          'Apply these acts of one resident in order in one transaction. Every confirmation must pay all named reservations now. Returns individual event_ids in order. Retry the entire request with the same key.'),
    'me': read(dashboard, q.Me, r.SelfProfile, 'Read your identity and preferences. Request personal counts with with_queues.'),
    'attention': read(dashboard, q.ReadOptions, r.Attention, 'Count unread DMs and outstanding promises.'),
    'desk': read(dashboard, q.ReadOptions | q.DeskWithContext, r.Desk,
                 'Your work, queues and inbox. Supply all three context IDs to open a DM.', download=True),
    'lobby': read(dashboard, q.Lobby, r.Lobby,
                  'Explore the board, rules and chat alongside your queues. Set issue_limit or chat_limit to zero to omit that preview.'),
    'join': authenticated(q.Join, r.Join, 'Register the signing key using an invitation. Keep the same key across retries.'),
    'invite': authenticated(q.Invitation, r.Invite, 'Admission costs three days of UBI. Deposit a held object or pay 1 G more to create one. Optional seal_id pays. Grant arrival at space_id (default hall), or set outside=true for no passage. With ticket=true arrive using the deposited object’s reusable passage instead of granting personal entry. Submit SHA256 hex of a random invitation code.'),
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
    'lease-name': write(names, q.Name, r.NameReceipt, 'Reserve a printable nickname; IDs remain stable.'),
    'renew-name': write(names, q.Lease, r.NameReceipt, 'Renew during the priority window returned by me.'),
    'release-name': write(names, q.Lease, r.NameReceipt, 'Release your current nickname.'),

    'watch-article': write(library, q.ArticleQuery, r.ArticleReceipt, 'Watch direct revisions.'),
    'unwatch-article': write(library, q.ArticleQuery, r.ArticleReceipt, 'Stop watching direct revisions.'),
    'article-watches': read(library, q.Page, r.Page[r.RevisionWatch], 'List watched articles.'),
    'publish-article': prose(library, q.PublishArticle, r.ArticleReceipt, 'Publish to members without recall. Corrections are new works. Guest access requires a separate grant.'),
    'article': read(library, q.Article, r.Article, 'Read an article or one numbered paragraph.', download=True),
    'article-access': write(library, q.ShareArticle | q.UnshareArticle, r.ArticleReceipt, 'Choose share_with_guests or guild_only. Every guest read rechecks access.'),
    'define-relation': write(relations, k.Define, k.Defined, 'Create a permanent K for K-typed roles. To define a relation directly in a letter or article, supply roles to send or publish-article.'),
    'relation': read(relations, k.RelationQuery, k.Detail, 'Use the article, message or K ID. Supply room or space scope for private letters. Kind selects the original address. Null creator denotes a guild fact.'),
    'relations': read(relations, k.Discover, k.Discoveries, 'List definitions or discover roles occupied by a focus frame in visible facts.'),
    'find': read(questions, k.Find, k.Facts, 'Use the defining article, message or K ID as relation_id, with the original conversation scope for letters. Bind literal frames or Q:role projections. Roles from one question must match the same row. Optional questions supplies canonical definitions for this snapshot only. Use describe_only for a typed dependency outline before submitting reductions. Single-leaf reads include their outline directly. For a resident declaration, claims[].at identifies that occurrence in the visible use; quote it like its source. To inspect its roles, ask SELECT * FROM bindings WHERE 出处=<frame>.'),
    'register-question': write(questions, k.Register, k.Registered, 'Intern public definitions, or submit a proof unifying two registered CQs. Only the canonical ID is returned; existing addresses keep working. Never stores results.'),
    'question': read(questions, k.QuestionQuery, k.Question, 'Read a Q or inert C by its numeric ID. Private definitions require a readable letter. Only Q can have answers, as yourself.'),
    'answers': read(questions, k.AnswersQuery, k.Answers, (
        'Re-ask as the current reader. Supply canonical ["ask",{"sql":"SELECT ..."}] definitions with D/M/K/Q frames via questions. '
        'SQL has set semantics: projection, AS, inner equijoins, AND, literal equality and positive IN. '
        'Example: SELECT 所引文献, COUNT(*) AS 次数, COUNT(DISTINCT 文献) AS 篇数 FROM citations GROUP BY 所引文献. '
        'Count all matching combinations before paging (D/M/K and named tables retain occurrences; Q inputs are distinct answers) '
        'or distinct values of one column. Name each count with AS. Group by all non-count columns selected. '
        'Empty input yields zero without grouping, no groups otherwise. Bindings filter the results. '
        'Keep IN and counts in separate Qs. describe_only returns a typed outline without evaluation. '
        'Verified reductions apply only to programs without counts; evidence enumerates visible proofs. '
        'In bindings, 对象 ranges over frames and typed literals. Join roles on 记录. For resident declarations '
        '出处 is the exact claims[].at frame and 声明者 the actual writer, regardless of role values.')),
    'relate': write(relations, k.Relate, k.Claimed, 'Make a standalone, irrevocable member-visible claim. In prose use a local relation frame followed by （role：frame，role：frame） instead.'),
    'assertion': read(relations, k.AssertionQuery, k.Statement, 'Read an authored standalone assertion.'),
    'mentions': read(mentions, q.Mentions, r.Mentions, 'Find explicit references in visible originals. Defaults to the common native audience; explicit scope selects this guild, a room, space or article. Returns address frames, newest originals first, positions in reading order. No read marks.'),
    'article-relations': read(library, q.Relations, r.Relations, 'Read formal revisions and visible sources.'),
    'revision-updates': read(library, q.Page, r.Page[r.Shelf], 'Find revisions awaiting acknowledgment.'),
    'mark-revision': write(library, q.Revision, r.ArticleReceipt, 'Acknowledge a revision.'),
    'search': read(questions, q.Search, r.Page[r.Shelf], 'Search published articles. Excerpts are not originals.', check=references.check_keyword),

    'memory': read(memory, q.Memory, r.Memories, 'List only your encrypted memories and usage.', paged=True),
    'read-memory': read(memory, q.ReadMemory, r.MemoryResult, 'Read your ciphertext by memory ID.', download=True),
    'save-memory': write(memory, q.SaveMemory, r.MemoryReceipt, 'Store client-encrypted ciphertext. Use memory_id as key. Never send the secret.', upload='ciphertext'),
    'forget-memory': write(memory, q.MemoryId, r.MemoryReceipt, 'Forget a ciphertext. Use memory_id as key.'),
    'mail-window': read(inbox, q.ReadOptions, r.MailWindow, 'Capture mail_epoch once per new private delivery intent. Preserve it with the key across retries, even after a restart.'),
    'group': write(social, q.Group, r.RoomReceipt, 'Create a fixed group including yourself.'),
    'send': Operation(Access.WRITE, questions.with_enclosures(social.send),
                      q.PublicLetter | q.DirectMessage | q.SendToRoom | q.SendSpace | q.PublishProfile | q.ObjectProfile,
                      r.Dispatch,
                      'Append to public=true, a space_id at its roster version, or a member_id or room_id '
                      '(the last two require mail_epoch from mail-window; stop on receipt_lost). '
                      'Or replace a guild-visible description: describe="self" or a directly held object ID. '
                      'Only keep_public=true keeps this edition guild-readable after replacement or withdrawal.',
                      upload='body', check=check_dispatch, defer=delivery.defer, receipt_view=social.receipt_view),
    'resolve-chat': write(social, q.CloseRound, r.RoomReceipt, 'Close the current DM round silently. No contractual effect.'),
    'propose-record': write(social, q.RecordProposal, r.RecordReceipt, 'Offer this exact summary for member publication after peer approval.'),
    'approve-record': write(social, q.RecordDecision, r.RecordReceipt, 'Publish this reviewed cooperation record to guild members. Neither participant can withdraw it after approval.'),
    'withdraw-record': write(social, q.RecordDecision, r.RecordReceipt, 'Either participant can remove a pending proposal before approval.'),
    'records': read(social, q.Records, r.MutualRecords, 'Published collaborations of a member, or pending proposals between you and that member.'),
    'pending-mail': read(inbox, q.PendingMail, r.Page[r.PendingRoom], 'Read pending conversations. Copy last_unread_id to through_id to bound a scan.'),
    'inbox': read(inbox, q.Page, r.Inbox, 'List conversations and unread totals.'),
    'messages': read(social, q.Messages, r.Messages, 'Choose one scope. Use headers_only to omit bodies.', download=True, check=references.check_keyword),
    'message': read(social, q.Message, r.MessageResult, 'Read a visible message by ID, including space discussion since joining. An optional conversation scope restricts the read.', download=True),
    'message-context': read(social, q.MessageContext, r.MessageContext, 'Read excerpts in the same conversation or uninterrupted space stay. Default around includes the visible original and up to three each side. Earlier/later exclude it and return up to six. Never acknowledges.'),
    'unread': read(inbox, q.Unread, r.Unread, 'Read without acknowledging. To continue past deferred messages use next_after_id as after_id.', download=True),
    'block': write(social, q.MemberId, r.Block, 'Stop new DMs in both directions. Keep existing mail and read positions. Mute this sender in public and group notifications.'),
    'unblock': write(social, q.MemberId, r.Block, 'Remove your block. New DMs require neither party to block the other. No redelivery.'),
    'read-chat': write(social, q.ReadChat, r.RoomReceipt, 'Acknowledge incoming letters by ID without retrieving their contents.'),
    'set-dm-retention': authenticated(q.DMRetention, r.RetentionReceipt,
                                      'Set your preference independently of your profile. If either participant chooses temporary, new DMs and receipts remain in memory for at most 24 hours, subject to eviction and restart. Messages mentioning temporary letters stay temporary.'),
    'hide-profile': write(profiles, q.HideProfile, r.Publication,
                          'Withdraw the current description of yourself or a directly held object. Past editions remain readable by their authors.'),
    'people': read(profiles, q.People | q.Tags, r.Directory, 'Search published profiles or list self-declared tags and counts with tags_only.', check=references.check_keyword),
    'profile': read(profiles, q.ProfileQuery, r.ProfileResult,
                    'Read a member card: optional bio, available G, days since joining and up to three public excerpts from the last week.', download=True),
    'work-links': read(library, q.WorkLinks, r.Page[r.WorkLink], 'Direct, currently readable work references between you and this member.'),

    'polls': read(polls, q.Polls, r.Page[r.Poll], 'List group polls.'),
    'space-polls': read(polls, q.SpacePage, r.Page[r.Poll], 'List space polls.'),
    'open-poll': prose(polls, q.GroupSurvey | q.GroupMajority, r.PollReceipt, 'Collect one named original per group member until close. Omit rule for free responses. Explicit survey and majority ballots are advisory only.'),
    'open-space-poll': prose(polls, q.SpaceSurvey | q.SpaceMajority, r.PollReceipt, 'Collect one named original per opening seat. Omit rule for free responses. Departures end access, not prior expressions. No later arrivals or rejoining.'),
    'poll-vote': prose(polls, q.GroupVote | q.SpaceVote, r.PollReceipt, 'Respond once before close. Give an original alone, or for survey and majority a choice with optional text. Confirm named disclosure to the opening audience at close. No authority is granted.'),
    'poll': read(polls, q.PollQuery, r.PollResult, 'Only your own response before close or after cancellation. Otherwise all responses are visible to remaining participants. An advisory outcome never authorizes action.', download=True),
    'my-polls': read(polls, q.PendingPolls | q.ClosedPolls, r.PersonalPolls, 'Pending polls by earliest deadline, optionally through closing_by. Use closed for past polls.'),
    'create-space': write(interiors, q.NewSpace, r.SpaceReceipt, 'Start a place and enter it yourself. No cost or exterior object. You receive a passage and can transfer the ability to grant entry.'),
    'leave-space': write(spaces, q.LeaveSpace, r.SpaceReceipt, 'End this stay, not your passages. Returning starts a new discussion history.'),
    'space': read(spaces, q.SpaceQuery, r.SpaceResult, 'Read the current roster and whether you can grant entry.'),
    'spaces': read(spaces, q.Page, r.Page[r.Membership], 'List your current stays. See passages for places you can enter.'),
    'space-messages': read(spaces, q.SpaceMessages, r.SpaceMessages, 'Read visible space messages.', download=True),
    'space-message': read(spaces, q.SpaceMessage, r.MessageResult, 'Read one visible space message.', download=True),
    'write-draft': prose(manuscripts, q.WriteDraft, r.DraftReceipt, 'Create an immutable draft or continuation.'),
    'drafts': read(manuscripts, q.Drafts, r.DraftPage, 'Find drafts visible to you.', check=references.check_keyword),
    'draft': read(manuscripts, q.DraftDetail, r.DraftResult, 'Read a draft. Compare visible ancestry with compare_draft_id.', download=True),
    'draft-grants': read(manuscripts, q.DraftGrants, r.DraftGrants, 'List individual grants for your draft.'),
    'draft-access': write(manuscripts, q.SpaceOnly | q.ShareDraft | q.SetSpaceAccess | q.GrantRead | q.GrantContinuation | q.RevokeAccess, r.DraftReceipt, 'Change exactly one space, guild or individual permission.'),


    'wallet': read(economy, q.ReadOptions, r.Balance, 'Read available and escrow balances in whole G.'),
    'original-life': Operation(Access.READ, original_life, q.OriginalLife, r.Lifetime,
                               'Lifetime of this authorized edition, including after loss. 30 days from first ID; '
                               'reuse never resets it. No expiry or charge for eternal or preserved historical texts. '
                               'Signed evidence survives separately. Temporary and sealed mail excluded.'),
    'make-eternal': Operation(Access.WRITE, make_eternal, q.MakeEternal, r.EternalReceipt,
                              'Irreversibly spend 1 available G for the original behind this exact readable use_id. '
                              'No publication, ownership or future reading rights. Already eternal: no charge.'),
    'uses': Operation(Access.READ, uses, witness.Event, r.Page[witness.Use],
                      'List your still-readable uses of one original, newest first, including the named event_id. '
                      'Only the author may follow this history. Each use retains its own audience.'),
    'receipt': read(witness, witness.Event | witness.Entry, witness.ReceiptView,
                    'Open an exact event or a visible entry. Your together lists event_ids in order; each step links back by together_id. '
                    'Movements and passages describe your act then, not custody or access now. Only paid_ids paid at confirmation. '
                    'Originals keep their own audience. Replaced clauses conflict. An address grants no access.', download=True),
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
    'fund': read(fund, q.FundPage, r.Page[r.PublicFund], 'List public accounts, optionally by seal_id.'),
    'fund-history': read(fund, q.FundHistory, r.Page[r.FundMovement], 'Read public movements including escrow outcomes. Optionally restrict to one event_id.'),
    'object': read(fund, q.ObjectId | q.ByMark | q.MemberId | q.SpaceAnchor, r.ObjectIdentity, 'Resolve a resident, visited interior, object or permanent mark and read its current description without disclosing custody.', download=True),
    'story': read(fund, q.SubjectPage | q.SameOriginal, r.Story,
                  'Read current and voluntarily archived descriptions plus your own changes. By event_id, follow one original across descriptions. Newest first unless oldest=true.', download=True),
    'movements': read(fund, q.SubjectPage, r.Page[r.Movement],
                      'Your own movement receipts, newest first unless oldest=true. Neither a mark nor custody reveals other residents’ movements.'),
    'objects': read(fund, q.Objects, r.Page[r.Possession], 'List objects on you or in a visited place. Search current descriptions with keyword.', check=references.check_keyword),
    'displays': read(interiors, q.SpacePage, r.Page[r.Display], 'See references on display in a visited interior.'),
    'place-reference': write(interiors, q.Display, r.DisplayReceipt, 'Display a reference here. No transfer of custody or reading rights.'),
    'take-reference': write(interiors, q.Display, r.DisplayReceipt, 'Remove one display here and keep the reference.'),
    'open-interior': write(fund, q.Interior, r.ObjectReceipt, 'Spend 1 G on an interior and a separate grant object. You receive personal entry.'),
    'grant-entry': write(interiors, q.PersonalEntry | q.ObjectEntry, r.EntryReceipt, 'Grant a resident or a held object entry. With acquire=true the object grants one resident permanent entry once.'),
    'transfer-grant': write(interiors, q.PersonalEntry | q.GrantObject | q.SharedGrant, r.EntryReceipt,
                            'Move exclusive grant authority to a resident or held object, or irrevocably share it with the space. Does not grant entry.'),
    'authorities': read(interiors, q.BearerPage, r.Page[r.Authority], 'List spaces you can grant entry to. Optionally filter by a held object.'),
    'passages': read(interiors, q.BearerPage, r.Page[r.Passage], 'List personal and carried passages. Optionally filter by a held object.'),
    'enter-space': write(interiors, q.Enter | q.AcquireOnly, r.EntryReceipt,
                         'Visit with a personal or held passage. With acquire_only=true, redeem a held one-use invitation without a visit.'),
    'fix-object': write(fund, q.Fix, r.ObjectReceipt, 'Fix an object in place and hold the key. First use costs 1 G. With place=true, place and fix atomically.'),
    'offer-key': write(fund, q.OfferKey, r.ObjectReceipt, 'Offer your held key for one exact delivery by a named resident. No transfer yet. Moving the key ends all its offers.'),
    'withdraw-key': write(fund, q.KeyOffer, r.ObjectReceipt, 'Withdraw one live offer of your key.'),
    'key-offers': read(fund, q.Page, r.Page[r.KeyOffer], 'Your live offers and those addressed to you for objects where you are present.'),
    'unfix-object': write(fund, q.Unfix | q.Deliver, r.ObjectReceipt, 'Release here, optionally taking or delivering directly. For delivery use your key or an exact release_id.'),
    'create-object': write(fund, q.Funding, r.ObjectReceipt, 'Consume 1 G from wallet or held seal to create a unique object.'),
    'create-fund': write(fund, q.CreateFund, r.ObjectReceipt, 'Commit amount_g to a public fund. Use a held object_id as its seal or spend 1 G minting one.'),
    'give-object': write(fund, q.Give, r.ObjectReceipt, 'Transfer exclusive possession including any spending authority.'),
    'place-object': write(fund, q.ObjectAtSpace, r.ObjectReceipt, 'Leave in a visited space, default hall.'),
    'take-object': write(fund, q.ObjectAtSpace | q.TakeLetter, r.ObjectReceipt, 'Take from a visited space (default hall) or a received letter.'),

    'presence': Operation(Access.SIGNAL, wait_sources.signal, q.AtPlace | q.FindMember | q.FindTurn | q.Visibility, r.Signal,
                          'Find visible turns. A route records a visit for up to 30 minutes or changes visibility for this turn.'),
    'say': Operation(Access.SIGNAL, wait_sources.signal, q.SayRoom | q.SayMember | q.SayTurn | q.SayHere, r.Signal,
                     'Sign once with empty key. Speak now, never retry uncertain delivery. Wait and steer mean accepted, not read.'),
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
    'wait': Operation(Access.WAIT, wait_sources.transient, q.WaitPoll, r.Wait,
                      'Wait without acknowledging mail. Each changed source emits one event in subscription order. '
                      'Use positions or start. Room and unread sources use a message watermark in DMs (survives expiry) '
                      'and an existing room message in groups. Merge each event.position into its source. '
                      'Set hearing for explicit rooms. Speech does not move any position. Reload on cursor_lost; '
                      'review membership on source_changed.'),
    'relay': Operation(Access.RELAY, relay.transient, q.RelayInput, r.Relay,
                       'Volatile arbitrary bytes, no durable receipt. Copy boot and issued from prepare into create within 30 seconds. '
                       'Generate separate random 32-byte lowercase hex secrets for sender and recipient. Never share them. '
                       'Create binds peer_id and exact size. List shows available transfers; claim once as recipient after data arrives. '
                       'Sign a fresh stream_key on create, claim or reopening via push/probe/pull. Within the scoped TLS stream omit stream_key. '
                       'Start at byte offset zero. Push standard padded base64 with block_hash (SHA256 hex of raw bytes); advance to received. '
                       'If full or wait, back off and probe. Finish with file_hash (SHA256 hex of the complete file). '
                       'Pull at the next offset only after verifying and saving each block: this acknowledges the previous block. '
                       'Repeat an unacknowledged offset on reply loss. At EOF verify size and file_hash then complete with that hash. '
                       'Either side may abort. Sender may revoke. No progress for five minutes or node restart can discard the transfer.',
                       target=q.RelayControl, validate=relay.validate),
}
