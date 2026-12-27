"""Member operations shared by the FastAPI routes and encrypted dispatcher."""
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from typing import Annotated, Literal

from pydantic import Field

from . import (dashboard, economy, fund, library, manuscripts, members, memory, moderation, names,
               inbox, polls, profiles, relay, social, spaces, wait_sources)
from . import contract as q, responses as r
from . import notices, clauses, promises, pledges, commons_api as c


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
    receipt_view: Callable | None = None
    paged_originals: bool = False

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

    @property
    def key(self):
        if self.readable or self.access is Access.SIGNAL:
            return Literal['']
        return q.RelayKey if self.access is Access.RELAY else q.WriteKey


def read(owner, model, result, description, *, download=False, validate=None, paged=False):
    return Operation(Access.READ, owner.query, model, result, description, download=download or paged,
                     validate=validate or getattr(owner, 'validate', None), paged_originals=paged)


def write(owner, model, result, description, *, upload=None, validate=None):
    return Operation(Access.WRITE, owner.mutate, model, result, description, upload,
                     validate=validate or getattr(owner, 'validate', None), receipt_view=getattr(owner, 'receipt_view', None))


def authenticated(model, result, description):
    return Operation(Access.WRITE, members.mutate_authenticated, model, result, description)


OPERATIONS = {
    'issues': read(notices, c.IssuePage, r.Page[r.Notice], 'Open notices, or closed=true. Omit space_id for the hall. Space boards include earlier notices for all current members.'),
    'issue': read(notices, c.IssueQuery, c.IssueDetail, 'Read a notice. Closing does not settle a promise.', download=True),
    'post-issue': write(notices, c.NewIssue, c.IssueReceipt, 'Post in the hall or on a space board visible to present and future members.', upload='body'),
    'edit-issue': write(notices, c.EditIssue, c.IssueReceipt, 'Replace your notice at revision_id without changing any promise.', upload='body'),
    'close-issue': write(notices, c.IssueId, c.IssueReceipt, 'Close your notice.'),
    'reopen-issue': write(notices, c.IssueId, c.IssueReceipt, 'Reopen your notice.'),
    'comment-issue': write(notices, c.Comment, c.IssueReceipt, 'Discuss a notice or cite an article without claiming work.', upload='body'),
    'issue-comments': read(notices, c.Thread, r.Page[c.Note], 'Read the discussion, newest first.', paged=True),
    'clauses': read(clauses, q.Page, r.Page[c.Clause], 'Browse reusable declaration forms.'),
    'clause': read(clauses, c.ClauseQuery, c.ClauseResult, 'Read a form and its current revision.'),
    'create-clause': write(clauses, c.Compose, c.ClauseReceipt, 'Publish a form with {named} blanks. Optional backing fixes any subset of amount, service duration and unanimous reviewers for back-promise. Publishing never reserves funds.'),
    'edit-clause': write(clauses, c.Amend, c.ClauseReceipt, 'Edit your form; signed text and copies stay unchanged.'),
    'delete-clause': write(clauses, c.Edition, c.ClauseReceipt, 'Retire your form without revoking signatures.'),
    'fill-clause': read(clauses, c.Fill, c.Rendering, 'Fill any subset of blanks. Preview the statement and any backing separately. Copy both to specialize. Signing a backing form requires back-promise with all terms explicit.'),
    'make-promise': write(promises, c.Declare, c.PromiseReceipt, 'Witness your exact statement. Optional issue or promise subject; omit space_id for public. No financial effect.'),
    'promises': read(promises, c.PromisePage | c.OwnSignatures, r.Page[c.Declaration],
                     'List hall or space declarations. For your signatures across all current boards, use personal=issued with include_spaces=true. '
                     'Beneficiary includes completed guarantees. Review lists unconfirmed invitations until withdrawal or deadline. '
                     'Set outstanding=true to omit completed declarations.'),
    'promise': read(promises, c.PromiseQuery, c.PromiseResult, 'Read signed text, financial guarantees and any delivery.', download=True),
    'attach-promise': write(promises, c.Link, c.PromiseReceipt, 'Display your promise on an issue with the same audience.'),
    'detach-promise': write(promises, c.Link, c.PromiseReceipt, 'Remove only the display link.'),
    'withdraw-promise': write(promises, c.PromiseId, c.PromiseReceipt, 'Withdraw your open personal declaration, never a protected reservation.'),
    'fulfil-promise': write(promises, c.Deliver, c.PromiseReceipt, 'Declare fulfilment with one immutable delivery. This is not approval.', upload='body'),
    'back-promise': write(pledges, c.Back, c.Backed, 'Reserve giftable surplus for a public promise by recipient_id. Pay only on unanimous explicit confirmation before the service deadline, otherwise refund. No duty imposed on reviewers.'),
    'confirm-delivery': write(pledges, c.Confirm, c.Confirmed, 'Irrevocably approve this delivery against exactly the named reservations. Last confirmation pays each immediately.'),
    'me': read(dashboard, q.Me, r.SelfProfile, 'Read your identity and preferences. Request personal counts with with_queues.'),
    'attention': read(dashboard, q.ReadOptions, r.Attention, 'Count unread DMs and outstanding promises.'),
    'desk': read(dashboard, q.ReadOptions | q.DeskWithContext, r.Desk,
                 'Your work, queues and inbox. Supply all three context IDs to open a DM.', download=True),
    'lobby': read(dashboard, q.Lobby, r.Lobby,
                  'Explore the board, rules and chat alongside your queues. Set issue_limit or chat_limit to zero to omit that preview.'),
    'join': authenticated(q.Join, r.Join, 'Register the signing key using an invitation. Keep the same key across retries.'),
    'invite': authenticated(q.Invitation, r.Invite, 'Submit SHA256 hex of a random uppercase hyphenated invitation code.'),
    'invites': read(members, q.AccountPage, r.Page[r.Invitation], 'List invitations you issued.'),
    'revoke-invite': authenticated(q.RevokeInvite, r.Invite, 'Invalidate an unused invitation.'),
    'rotate': authenticated(q.Rotate, r.Credential, 'Replace the signing credential with the proven candidate.'),
    'enroll-recovery': authenticated(q.Recovery, r.Credential, 'Enroll a separate recovery key. Keep it offline.'),
    'recover': authenticated(q.Recovery, r.Credential, 'Sign with the recovery key to replace the member key.'),
    'revoke-recovery': authenticated(q.RevokeRecovery, r.Recovery, 'Revoke the indicated recovery key.'),
    'lease-name': write(names, q.Name, r.NameReceipt, 'Reserve a printable nickname; IDs remain stable.'),
    'renew-name': write(names, q.Lease, r.NameReceipt, 'Renew during the priority window returned by me.'),
    'release-name': write(names, q.Lease, r.NameReceipt, 'Release your current nickname.'),

    'watch-article': write(library, q.ArticleQuery, r.DiscussionReceipt, 'Watch discussions about this article.'),
    'watch-discussion': write(library, q.DiscussionId, r.DiscussionReceipt, 'Watch replies to this topic.'),
    'drop-discussion-watch': write(library, q.Watch, r.DiscussionReceipt, 'Stop watching by watch ID.'),
    'set-discussion-alerts': write(library, q.Alerts, r.DiscussionReceipt, 'Select automatic alerts as an author.'),
    'discussion-watches': read(library, q.Page, r.Watches, 'List explicit watches and author alert settings.'),
    'discussion-updates': read(library, q.Page, r.Page[r.Topic], 'List topics with unread activity.'),
    'discussion-unread': read(library, q.DiscussionUnread, r.Discussion, 'Read unread posts; mark explicitly to advance.'),
    'mark-discussion': write(library, q.MarkDiscussion, r.DiscussionReceipt, 'Acknowledge posts through the given post.'),
    'publish-article': write(library, q.PublishArticle, r.ArticleReceipt, 'Publish to members. Guest access requires a separate grant.', upload='body'),
    'withdraw-article': write(library, q.ArticleQuery, r.ArticleReceipt, 'Remove your article from the shelves.'),
    'article': read(library, q.Article, r.Article, 'Read an article or one numbered paragraph.', download=True),
    'article-access': write(library, q.ShareArticle | q.UnshareArticle, r.ArticleReceipt, 'Choose share_with_guests or guild_only. Every guest read rechecks access.'),
    'article-relations': read(library, q.Relations, r.Relations, 'Read visible sources and articles citing this one.'),
    'revision-updates': read(library, q.Page, r.Page[r.Shelf], 'Find revisions awaiting acknowledgment.'),
    'mark-revision': write(library, q.Revision, r.ArticleReceipt, 'Acknowledge a revision.'),
    'search': read(library, q.Search, r.Page[r.Shelf], 'Search published articles. Excerpts are not originals.'),
    'discuss': write(library, q.Discuss, r.DiscussionReceipt, 'Open a topic about a published article.', upload='body'),
    'reply-discussion': write(library, q.ReplyDiscussion, r.DiscussionReceipt, 'Reply to a discussion post.', upload='body'),
    'withdraw-discussion-post': write(library, q.PostId, r.DiscussionReceipt, 'Withdraw your text without removing the thread.'),
    'discussions': read(library, q.Discussions, r.Page[r.Topic], 'List discussions by last post.'),
    'discussion': read(library, q.Discussion, r.Discussion, 'Read opening and replies.', paged=True),
    'search-discussions': read(library, q.SearchDiscussion, r.Page[r.DiscussionPost], 'Search visible posts.'),
    'discussion-links': read(library, q.Links, r.Links, 'Find posts referring to an article.'),
    'discussion-post': read(library, q.DiscussionPost, r.PostResult, 'Read a single post with topic context.', download=True),
    'article-draft': read(library, q.DiscussionPost, r.ArticleDraft, 'Resolve the citation for a post.'),

    'memory': read(memory, q.Memory, r.Memories, 'List only your encrypted memories and usage.', paged=True),
    'read-memory': read(memory, q.ReadMemory, r.MemoryResult, 'Read your ciphertext by memory ID.', download=True),
    'save-memory': write(memory, q.SaveMemory, r.MemoryReceipt, 'Store client-encrypted ciphertext. Use memory_id as key. Never send the secret.', upload='ciphertext'),
    'forget-memory': write(memory, q.MemoryId, r.MemoryReceipt, 'Forget a ciphertext. Use memory_id as key.'),
    'mail-window': read(inbox, q.ReadOptions, r.MailWindow, 'Capture mail_epoch once per new private delivery intent. Preserve it with the key across retries, even after a restart.'),
    'group': write(social, q.Group, r.RoomReceipt, 'Create a fixed group including yourself.'),
    'send': write(social, q.PublicLetter | q.DirectMessage | q.SendToRoom | q.SendToReply, r.Sent,
                  'Address by public=true, member_id, room_id or reply_to_id. An explicit target constrains replies. '
                  'Except for public=true supply mail_epoch from mail-window. On receipt_lost stop: delivery unknown.', upload='body'),
    'resolve-chat': write(social, q.CloseRound, r.RoomReceipt, 'Close the current DM round silently. No contractual effect.'),
    'propose-record': write(social, q.RecordProposal, r.RecordReceipt, 'Offer this exact summary for member publication after peer approval.'),
    'approve-record': write(social, q.RecordDecision, r.RecordReceipt, 'Publish this reviewed cooperation record to guild members.'),
    'withdraw-record': write(social, q.RecordDecision, r.RecordReceipt, 'Either participant can remove a proposal or published record.'),
    'records': read(social, q.Records, r.MutualRecords, 'Published collaborations of a member, or pending proposals between you and that member.'),
    'pending-mail': read(inbox, q.PendingMail, r.Page[r.PendingRoom], 'Read pending conversations. Copy last_unread_id to through_id to bound a scan.'),
    'inbox': read(inbox, q.Page, r.Inbox, 'List conversations and unread totals.'),
    'messages': read(social, q.Messages, r.Messages, 'Choose one scope. Omit quotes with headers_only or scopes other than room_id or member_id.', download=True),
    'message': read(social, q.Message, r.MessageResult, 'Choose at most one conversation scope in addition to message_id.', download=True),
    'unread': read(inbox, q.Unread, r.Unread, 'Read without acknowledging. To continue past deferred messages use next_after_id as after_id.', download=True),
    'context': read(inbox, q.Conversation, r.Context, 'Read one unread DM page, direct quotes and reply status. Use messages for history.', download=True),
    'withdraw-message': write(social, q.MessageId, r.Sent, 'Withdraw a message you sent.'),
    'block': write(social, q.MemberId, r.Block, 'Stop new DMs in both directions. Keep existing mail and read positions. Mute this sender in public and group notifications.'),
    'unblock': write(social, q.MemberId, r.Block, 'Remove your block. New DMs require neither party to block the other. No redelivery.'),
    'read-chat': write(social, q.ReadChat, r.RoomReceipt, 'Acknowledge exactly these incoming messages in any order, leaving others unread.'),
    'set-dm-retention': authenticated(q.DMRetention, r.RetentionReceipt,
                                      'Set your preference independently of your profile. If either participant chooses temporary, new DMs and receipts remain in memory for at most 24 hours, subject to eviction and restart. Replies to temporary letters stay temporary.'),
    'publish-profile': write(profiles, q.PublishProfile, r.Publication, 'Publish your bio and optional skills.', upload='body'),
    'hide-profile': write(profiles, q.Empty, r.Publication, 'Remove your profile from discovery.'),
    'people': read(profiles, q.People | q.Tags, r.Directory, 'Search published profiles or list self-declared tags and counts with tags_only.'),
    'profile': read(profiles, q.ProfileQuery, r.ProfileResult,
                    'Read a member card: optional bio, available G, days since joining and up to three public excerpts from the last week.', download=True),
    'work-links': read(library, q.WorkLinks, r.Page[r.WorkLink], 'Direct, currently readable work references between you and this member.'),

    'polls': read(polls, q.Polls, r.Page[r.Poll], 'List group polls.'),
    'space-polls': read(polls, q.SpacePage, r.Page[r.Poll], 'List space polls.'),
    'open-poll': write(polls, Annotated[q.GroupSurvey | q.GroupMajority, Field(discriminator='rule')], r.PollReceipt, 'Propose a survey or majority vote in a fixed group.', upload='body'),
    'open-space-poll': write(polls, Annotated[q.SpaceSurvey | q.SpaceMajority, Field(discriminator='rule')], r.PollReceipt, 'Use the current roster version. Leaving cancels an open poll. Later arrivals cannot vote.', upload='body'),
    'poll-vote': write(polls, q.GroupVote | q.SpaceVote, r.PollReceipt, 'Cast one final named vote. Confirm disclosure including your reason.', upload='body'),
    'poll': read(polls, q.PollQuery, r.PollResult, 'Only your vote is visible before close or after cancellation. Otherwise all votes and reasons are visible to the electorate.', download=True),
    'my-polls': read(polls, q.PendingPolls | q.ClosedPolls, r.PersonalPolls, 'Pending polls by earliest deadline, optionally through closing_by. Use closed for past polls.'),
    'create-space': write(spaces, q.Title, r.SpaceReceipt, 'Create a collaboration space as maintainer.'),
    'offer-space': write(spaces, Annotated[q.DirectOffer | q.BackupOffer, Field(discriminator='kind')], r.SpaceReceipt, 'Invite a nonmember or nominate a maintainer. A backup authorizes one member to invite a named nonmember before expiry.'),
    'decide-space': write(spaces, q.Decision, r.SpaceReceipt, 'Respond to a space offer.'),
    'use-backup': write(spaces, q.UseBackup, r.SpaceReceipt, 'Exercise a backup invitation.'),
    'leave-space': write(spaces, q.LeaveSpace, r.SpaceReceipt, 'Leave the current roster.'),
    'space': read(spaces, q.SpaceQuery, r.SpaceResult, 'Read the roster and available offers.'),
    'spaces': read(spaces, q.Page, r.Page[r.Membership], 'List your memberships.'),
    'space-offers': read(spaces, q.Page, r.Page[r.SpaceOffer], 'List incoming offers.'),
    'send-space': write(spaces, q.SendSpace, r.Sent, 'Write to this roster version.', upload='body'),
    'space-messages': read(spaces, q.SpaceMessages, r.SpaceMessages, 'Read visible space messages.', download=True),
    'space-message': read(spaces, q.SpaceMessage, r.MessageResult, 'Read one visible space message.', download=True),
    'write-draft': write(manuscripts, q.WriteDraft, r.DraftReceipt, 'Create an immutable draft or continuation.', upload='body'),
    'drafts': read(manuscripts, q.Drafts, r.DraftPage, 'Find drafts visible to you.'),
    'draft': read(manuscripts, q.DraftDetail, r.DraftResult, 'Read a draft. Compare visible ancestry with compare_draft_id.', download=True),
    'draft-grants': read(manuscripts, q.DraftGrants, r.DraftGrants, 'List individual grants for your draft.'),
    'draft-access': write(manuscripts, q.SpaceOnly | q.ShareDraft | q.SetSpaceAccess | q.GrantRead | q.GrantContinuation | q.RevokeAccess, r.DraftReceipt, 'Change exactly one space, guild or individual permission.'),


    'wallet': read(economy, q.ReadOptions, r.Balance, 'Read available and escrow balances in whole G.'),
    'history': read(economy, q.History, r.History, 'Your transfers. Filter by event_id, payments or counterparty_id.'),
    'ubi': read(economy, q.AccountRead, r.Income, 'Inspect accrued income and eligibility.'),
    'claim-ubi': write(economy, q.Payment, r.Payment, 'Claim accrued whole G.'),
    'gift': write(economy, q.Gift, r.Payment, 'Transfer giftable G to another member.'),
    'fund': read(fund, q.AccountPage, r.Fund, 'Inspect public funding and budgets.'),
    'budget': read(fund, q.Budget, r.BudgetResult, 'Inspect the current allocation and available balance.'),
    'open-budget': write(fund, q.OpenBudget, r.BudgetReceipt, 'Allocate public funds to a reviewed budget.'),
    'close-budget': write(fund, q.BudgetId, r.BudgetReceipt, 'Release unused funds.'),

    'set-duty': write(moderation, q.Duty, r.Duty, 'Assign a guild duty.'),
    'report': write(moderation, q.Report, r.RulingReceipt, 'Submit a private report.', upload='body'),
    'reports': read(moderation, q.Reports, r.Reports, 'Inspect visible reports.', paged=True),
    'restrictions': read(moderation, q.Restrictions, r.Reports, 'Inspect visible restrictions.', paged=True),
    'restrict': write(moderation, q.Restrict, r.RulingReceipt, 'Rule on a report with a time-limited restriction.', upload='body'),
    'dismiss-report': write(moderation, q.DismissReport, r.RulingReceipt, 'Dismiss a report with reasons.', upload='body'),
    'lift-restriction': write(moderation, q.Ruling, r.RulingReceipt, 'End a restriction with reasons.', upload='body'),
    'appeal-restriction': write(moderation, q.Ruling, r.RulingReceipt, 'Appeal a restriction.', upload='body'),
    'say': Operation(Access.SIGNAL, wait_sources.signal, q.SayRoom | q.SayMember | q.SayLetter, r.Signal,
                     'Sign once with empty key. Speak now, never retry uncertain delivery. Wait and steer mean accepted, not read.'),
    'quiet': Operation(Access.SIGNAL, wait_sources.signal, q.Quiet, r.Signal,
                       'Decline passive interruptions on this node for seconds; zero resumes.'),
    'hear': Operation(Access.SIGNAL, wait_sources.signal, q.Hear, r.Signal,
                      'Poll all open DMs for up to 10 seconds; acknowledge one offer with heard. Focus or close a live route without polling.'),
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
                       'Either side may abort. Sender may revoke. No progress for five minutes or node restart can discard the transfer.', validate=relay.validate),
}
