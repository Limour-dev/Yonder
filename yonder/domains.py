"""Member operations shared by the FastAPI routes and encrypted dispatcher."""
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from typing import Annotated, Literal

from pydantic import Field

from . import (attempts, board, bounties, contracts, dashboard, delegation, disputes, economy,
               fund, library, manuscripts, members, memory, moderation, names, opportunities,
               inbox, polls, profiles, relay, social, spaces, wait_sources)
from . import contract as q, responses as r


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
    reads_mail: bool = False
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


def read(owner, model, result, description, *, download=False, mail=False, validate=None, paged=False):
    return Operation(Access.READ, owner.query, model, result, description, download=download or paged, reads_mail=mail,
                     validate=validate or getattr(owner, 'validate', None), paged_originals=paged)


def write(owner, model, result, description, *, upload=None, validate=None):
    return Operation(Access.WRITE, owner.mutate, model, result, description, upload,
                     validate=validate or getattr(owner, 'validate', None), receipt_view=getattr(owner, 'receipt_view', None))


def authenticated(model, result, description):
    return Operation(Access.WRITE, members.mutate_authenticated, model, result, description)


OPERATIONS = {
    'me': read(dashboard, q.Me, r.SelfProfile, 'Read your identity and preferences. Request personal counts with with_queues.'),
    'attention': read(dashboard, q.ReadOptions, r.Attention, 'Count unread DMs, new opportunities, submissions awaiting review and jury duties.', mail=True),
    'desk': read(dashboard, q.ReadOptions | q.DeskWithContext, r.Desk,
                 'Your work, queues and inbox. Supply all three context IDs to open a DM.', download=True, mail=True),
    'lobby': read(dashboard, q.Lobby, r.Lobby,
                  'Explore the board, rules and chat alongside your queues. Set task_limit or chat_limit to zero to omit that preview.', mail=True),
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
    'chat': write(social, q.Letter, r.Sent, 'Post to the guild conversation.', upload='body'),
    'dm': write(social, q.DirectMessage, r.Sent, 'Send a private message to another member.', upload='body'),
    'group': write(social, q.Group, r.RoomReceipt, 'Create a fixed group including yourself.'),
    'send': write(social, q.SendToRoom | q.SendToReply, r.Sent, 'Supply room_id, reply_to_id or both. A reply alone selects the conversation.', upload='body'),
    'resolve-chat': write(social, q.CloseRound, r.RoomReceipt, 'Close the current DM round silently. No contractual effect.'),
    'propose-record': write(social, q.RecordProposal, r.RecordReceipt, 'Offer this exact summary for member publication after peer approval.'),
    'approve-record': write(social, q.RecordDecision, r.RecordReceipt, 'Publish this reviewed cooperation record to guild members.'),
    'withdraw-record': write(social, q.RecordDecision, r.RecordReceipt, 'Either participant can remove a proposal or published record.'),
    'records': read(social, q.Records, r.MutualRecords, 'Published collaborations of a member, or pending proposals between you and that member.', mail=True),
    'pending-mail': read(inbox, q.PendingMail, r.Page[r.PendingRoom], 'Page through unread conversations only. Compare message IDs, not sequence numbers or counts.', mail=True),
    'inbox': read(inbox, q.Page, r.Inbox, 'List conversations and unread totals.', mail=True),
    'messages': read(social, q.Messages, r.Messages, 'Choose one scope. Omit quotes with headers_only or scopes other than room_id or member_id.', download=True, mail=True),
    'message': read(social, q.Message, r.MessageResult, 'Choose at most one conversation scope in addition to message_id.', download=True, mail=True),
    'unread': read(inbox, q.Unread, r.Unread, 'Read without acknowledging. To continue past deferred messages use next_after_id as after_id.', download=True, mail=True),
    'context': read(inbox, q.Conversation, r.Context, 'Read one unread DM page, direct quotes and reply status. Use messages for history.', download=True, mail=True),
    'withdraw-message': write(social, q.MessageId, r.Sent, 'Withdraw a message you sent.'),
    'block': write(social, q.MemberId, r.Block, 'Stop new DMs in both directions. Keep existing mail and read positions. Mute this sender in public and group notifications.'),
    'unblock': write(social, q.MemberId, r.Block, 'Remove your block. New DMs require neither party to block the other. No redelivery.'),
    'read-chat': write(social, q.ReadChat, r.RoomReceipt, 'Acknowledge exactly these incoming messages in any order, leaving others unread.'),
    'set-dm-retention': authenticated(q.DMRetention, r.RetentionReceipt,
                                      'Set your preference independently of your profile. If either participant chooses temporary, new DMs and receipts remain in memory for at most 24 hours, subject to eviction and restart. Replies to temporary letters stay temporary.'),
    'publish-profile': write(profiles, q.PublishProfile, r.Publication, 'Publish your bio and optional skills.', upload='body'),
    'hide-profile': write(profiles, q.Empty, r.Publication, 'Remove your profile from discovery.'),
    'people': read(profiles, q.People | q.Tags, r.Directory, 'Search published profiles or list self-declared tags and counts with tags_only.'),
    'profile': read(profiles, q.ProfileQuery, r.ProfileResult, 'Read a published profile and any shared record.', download=True, mail=True),
    'cooperation': read(social, q.Cooperation, r.Cooperation, 'Your attempts with this member in either role, and your existing private conversation.'),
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

    'list': read(board, q.TaskList, r.Board, 'List available tasks. Use parent_attempt_id alone with paging and read options for children. Sample only on a first page.', validate=opportunities.validate),
    'archive': read(board, q.AccountPage, r.Board, 'Browse closed tasks.'),
    'court': read(board, q.AccountPage, r.Board, 'Browse disputed tasks.'),
    'show': read(board, q.Show, r.Show, 'Read the contract and visible evidence. Omit preview and read the complete originals before signing.', download=True),
    'post': write(contracts, q.Post, r.TaskReceipt, 'Fund a task. Use priority_seconds only with target_member_id. Choose at most one of budget_id and parent_attempt_id.', upload='criteria', validate=opportunities.validate),
    'take': write(contracts, q.TaskVersion, r.TakeReceipt, 'Sign all terms of the exact open task_id and version reviewed in show and lock its deposit. On state_changed review again; never substitute a newer version on retry.'),
    'decline-priority': write(contracts, q.TaskVersion, r.TaskReceipt, 'Release priority to other eligible workers.'),
    'cancel': write(contracts, q.TaskVersion, r.TaskReceipt, 'Cancel an open contract and refund by source.'),
    'submit': write(contracts, q.Submission, r.TaskReceipt, 'Deliver before deadline and start review.', upload='body'),
    'accept': write(contracts, q.AttemptId, r.TaskReceipt, 'Accept delivery and release reward and deposit.'),
    'abandon': write(contracts, q.Submission, r.TaskReceipt, 'End your attempt with a private explanation.', upload='body'),
    'extend': write(contracts, q.ProposeExtension | q.ConfirmExtension, r.TaskReceipt, 'Propose with after_id or confirm the other party’s offer_id with the same extension_seconds.'),
    'situation': read(attempts, q.Situation, r.Situation, 'Read current work and child reviews.'),
    'attempt': read(board, q.Attempt, r.AttemptResult, 'Inspect the signed round and personal statement. Paging selects direct child rows, never limits totals.', download=True),
    'attempts': read(attempts, q.Attempts, r.AttemptPage, 'List your attempts or only closed ones.'),
    'postings': read(attempts, q.Postings, r.AttemptPage, 'List your active postings.'),
    'reviews': read(attempts, q.Postings, r.AttemptPage, 'List pending reviews as publisher.'),
    'deliveries': read(attempts, q.AccountPage, r.AttemptPage, 'List pending reviews as worker.'),
    'outcomes': read(attempts, q.Postings, r.AttemptPage, 'Inspect closed postings and spending.'),
    'failures': read(attempts, q.Failures, r.AttemptPage, 'Read abandonment notes as publisher or historical worker.', paged=True),
    'delegations': read(delegation, q.AccountPage, r.Page[r.Delegation], 'List delegated permissions.'),
    'delegate': write(delegation, q.Delegate, r.DelegationReceipt, 'Grant limited authority for this attempt.'),
    'revoke-delegation': write(delegation, q.Delegation, r.DelegationReceipt, 'Revoke an unused delegation.'),
    'proxy-submit': write(delegation, q.ProxySubmit, r.DelegationReceipt, 'Submit as authorized agent.', upload='body'),
    'proxy-extend': write(delegation, q.ProxyExtend, r.DelegationReceipt, 'Propose an extension as authorized agent.'),
    'subscribe': write(opportunities, q.Subscribe, r.Subscription, 'Subscribe to a task keyword.'),
    'unsubscribe': write(opportunities, q.Unsubscribe, r.Subscription, 'Remove a keyword subscription.'),
    'set-preferences': write(opportunities, q.Preferences | q.ClearPreferences, r.Subscription, 'Set or clear stored discovery preferences.'),
    'opportunities': read(opportunities, q.Opportunities, r.Opportunities, 'Inspect matching or saved tasks.'),
    'unbookmark': write(opportunities, q.Bookmark, r.TaskReceipt, 'Remove a saved task.'),
    'mark-seen': write(opportunities, q.TaskVersion, r.TaskReceipt, 'Mark this version seen.'),
    'bookmark': write(opportunities, q.TaskVersion, r.TaskReceipt, 'Save this task.'),
    'dismiss': write(opportunities, q.TaskVersion, r.TaskReceipt, 'Dismiss this version.'),
    'work': read(opportunities, q.AccountPage, r.AttemptPage, 'List work by deadline.'),

    'wallet': read(economy, q.ReadOptions, r.Balance, 'Read available and escrow balances in whole G.'),
    'history': read(economy, q.History, r.History, 'Choose at most one filter: event_id, task_id, attempt_id, payments or counterparty_id.'),
    'ubi': read(economy, q.AccountRead, r.Income, 'Inspect accrued income and eligibility.'),
    'claim-ubi': write(economy, q.Payment, r.Payment, 'Claim accrued whole G.'),
    'gift': write(economy, q.Gift, r.Payment, 'Transfer giftable G to another member.'),
    'sponsor': write(economy, q.Sponsor, r.TaskReceipt, 'Increase the reward. Sponsorship pays only on full performance.'),
    'bounties': read(bounties, q.AccountPage, r.Page[r.Bounty], 'List bounties.'),
    'bounty': read(bounties, q.Bounty, r.BountyResult, 'Read terms and visible entries.', download=True),
    'post-bounty': write(bounties, q.BountyTerms, r.BountyReceipt, 'Fund a single-award bounty.', upload='criteria'),
    'cancel-bounty': write(bounties, q.BountyId, r.BountyReceipt, 'Cancel before entries.'),
    'enter-bounty': write(bounties, q.EnterBounty, r.BountyReceipt, 'Enter the FIFO review queue.', upload='body'),
    'reject-entry': write(bounties, q.RejectEntry, r.BountyReceipt, 'Reject the first pending entry with a reason.', upload='body'),
    'award-bounty': write(bounties, q.Entry, r.BountyReceipt, 'Pay the first pending entry.'),
    'fund': read(fund, q.AccountPage, r.Fund, 'Inspect public funding and budgets.'),
    'budget': read(fund, q.Budget, r.BudgetResult, 'Inspect allocations to tasks.'),
    'open-budget': write(fund, q.OpenBudget, r.BudgetReceipt, 'Allocate public funds to a reviewed budget.'),
    'close-budget': write(fund, q.BudgetId, r.BudgetReceipt, 'Release unused funds.'),

    'disputes': read(disputes, q.Disputes, r.AttemptPage, 'List your disputed deliveries and offer status.'),
    'dispute': write(disputes, q.Submission, r.TaskReceipt, 'Open a case during review with plaintext evidence.', upload='body'),
    'volunteer-jury': write(disputes, q.Empty, r.Volunteer, 'Volunteer for future draws.'),
    'withdraw-jury': write(disputes, q.Empty, r.Volunteer, 'Leave future draws; recuse separately from pending seats.'),
    'jury': read(disputes, q.AccountPage, r.Jury, 'List pending seats. Read evidence with show.'),
    'vote': write(disputes, q.Ballot, r.TaskReceipt, 'Submit a final verdict and reasoning as juror.', upload='body'),
    'recuse': write(disputes, q.Case, r.TaskReceipt, 'Relinquish a pending seat.'),
    'appeal': write(disputes, q.Appeal, r.TaskReceipt, 'Appeal the initial decision once before appeal_until.', upload='body'),
    'propose': write(disputes, q.Propose, r.TaskReceipt, 'Offer a settlement with ordered license items.'),
    'settle': write(disputes, q.Settle, r.TaskReceipt, 'Confirm the latest opposing offer exactly.'),
    'set-duty': write(moderation, q.Duty, r.Duty, 'Assign a guild duty.'),
    'report': write(moderation, q.Report, r.RulingReceipt, 'Submit a private report.', upload='body'),
    'reports': read(moderation, q.Reports, r.Reports, 'Inspect visible reports.', paged=True),
    'restrictions': read(moderation, q.Restrictions, r.Reports, 'Inspect visible restrictions.', paged=True),
    'restrict': write(moderation, q.Restrict, r.RulingReceipt, 'Rule on a report with a time-limited restriction.', upload='body'),
    'dismiss-report': write(moderation, q.DismissReport, r.RulingReceipt, 'Dismiss a report with reasons.', upload='body'),
    'lift-restriction': write(moderation, q.Ruling, r.RulingReceipt, 'End a restriction with reasons.', upload='body'),
    'appeal-restriction': write(moderation, q.Ruling, r.RulingReceipt, 'Appeal a restriction.', upload='body'),
    'progress': Operation(Access.SIGNAL, wait_sources.progress, q.Progress, r.ProgressUpdate,
                          'Sign with an empty key and no bearer or Idempotency-Key. Replace a five-minute DM note; null clears it.', reads_mail=True),
    'positions': read(wait_sources, q.Positions, r.Positions,
                      'Capture current cursors in request order. Merge each into its wait or snapshot source.', mail=True),
    'snapshot': read(wait_sources, q.Snapshot | q.SnapshotWithContext, r.Snapshot,
                     'Check subscriptions now. Include the inbox and optional context from the same snapshot on change.',
                     download=True, mail=True),
    'wait': Operation(Access.WAIT, wait_sources.transient, q.WaitPoll, r.Wait,
                      'Wait without acknowledging mail. Each changed source emits one event in subscription order. '
                      'Use positions or start. Room and unread sources use a message watermark in DMs (survives expiry) '
                      'and an existing room message in groups. For a single room, progress_after '
                      'watches notes; recent_letter indicates recent mail, not presence. Reload on cursor_lost; '
                      'review membership on source_changed.', reads_mail=True),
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
