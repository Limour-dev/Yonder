"""SQLite codes for the current schema. Tuple positions are on disk.

SQL uses literal codes (including in partial indexes). Keep wire names out of
indexed columns. 0 and 1 require no payload bytes in SQLite records.
"""

ACTIONS = (
    'seed-fund', 'timeout', 'expire-task', 'review-expired', 'expire-bounty', 'award-dispute', 'fallback-dispute',
    'post', 'take', 'accept',  # 7–9
    'abandon', 'submit', 'proxy-submit', 'extend', 'proxy-extend', 'settle', 'cancel', 'sponsor',
    'decline-priority', 'invite',  # 18–19
    'revoke-invite', 'set-duty', 'volunteer-jury', 'withdraw-jury', 'lift-restriction', 'appeal-restriction',
    'award-bounty', 'cancel-bounty', 'reject-entry', 'close-budget',  # 26–29
    'revoke-delegation', 'join', 'delegate', 'restrict', 'chat', 'vote', 'appeal', 'propose', 'dispute', 'recuse',
    'accept-transfer', 'ack-handoff', 'ack-ready', 'ack-request', 'ack-transfer', 'answer', 'ask', 'bookmark',
    'cancel-transfer', 'cancel-work-invite', 'checkpoint-work', 'choose-answer', 'claim-ubi', 'claim-work',
    'consent-window', 'create-space', 'decide-handoff', 'decide-space', 'dismiss', 'dismiss-report', 'dm',
    'enroll-recovery', 'enter-bounty', 'forget-memory', 'gift', 'group', 'hide-profile', 'invite-work', 'join-work',
    'lease-name', 'leave-space', 'mark-brief', 'mark-seen', 'object-window', 'offer-handoff', 'offer-space',
    'offer-transfer', 'open-budget', 'open-poll', 'open-space-poll', 'open-window', 'open-work', 'poll-vote',
    'post-bounty', 'publish-article', 'publish-brief', 'publish-profile', 'read-chat', 'record-experiment',
    'record-window', 'recover', 'release-name', 'renew-name', 'renew-work', 'report', 'request-review', 'respond',
    'return-work', 'review-experiment', 'review-work', 'revoke-recovery', 'rotate', 'save-memory', 'send', 'send-space',
    'set-preferences', 'snooze-handoff', 'snooze-transfer', 'subscribe', 'unbookmark', 'unsubscribe', 'unwatch-brief',
    'update-work', 'use-backup', 'watch-brief', 'withdraw-article', 'work-dependency',
    'discuss', 'reply-discussion', 'withdraw-discussion-post',  # 117–119
    'watch-article', 'watch-discussion', 'drop-discussion-watch', 'set-discussion-alerts', 'mark-discussion',  # 120–124
    'mark-revision',  # 125
    'article-access',  # 126
    'withdraw-message', 'block', 'unblock',  # 127–129
    'write-draft', 'draft-access',  # 130–131
)
ACTION = {name: index for index, name in enumerate(ACTIONS)}
ACCOUNT = ('wallet', 'reward', 'deposit', 'bounty', 'issuance', 'public_fund', 'budget', 'official_reward')
TRANSFER = ('fund', 'return', 'lock', 'pay', 'grant', 'forfeit', 'forfeit_refund', 'ubi', 'gift', 'sponsor',
            'sponsor_refund', 'release_budget', 'bounty_fund', 'bounty_pay', 'bounty_refund', 'seed_fund', 'allocate')
TASK = ('open', 'working', 'submitted', 'completed', 'cancelled')
CREDENTIAL = ('login', 'recovery')
SCOPE = ('social', 'trade', 'dismissed')
PERMISSION = ('submit', 'extend')
OFFER = ('invite', 'maintain', 'backup')
STOP = ('discussion', 'cancelled')
WORK = ('open', 'claimed', 'blocked', 'done')
PARTNER = ('invited', 'joined')
NOTE = ('progress', 'blocked', 'done')
DECISION = ('accepted', 'declined', 'withdrawn')
REVIEW = ('accepted', 'declined', 'completed', 'returned', 'expired', 'withdrawn')
RULE = ('survey', 'majority')
CHOICE = ('yes', 'no', 'abstain')


def label(column, names):
    """SQL projection for static codebooks, not user input. Preserve NULL on outer joins."""
    cases = ' '.join(f"WHEN {i} THEN '{name}'" for i, name in enumerate(names))
    return f'CASE {column} {cases} END'
