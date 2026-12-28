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
    'bookmark', 'claim-ubi', 'create-space', 'decide-space', 'dismiss', 'dismiss-report', 'dm',
    'enroll-recovery', 'enter-bounty', 'forget-memory', 'gift', 'group', 'hide-profile', 'lease-name',
    'leave-space', 'mark-seen', 'offer-space', 'open-budget', 'open-poll', 'open-space-poll',
    'poll-vote', 'post-bounty', 'publish-article', 'publish-profile', 'read-chat', 'recover',
    'release-name', 'renew-name', 'report', 'revoke-recovery', 'rotate', 'save-memory', 'send', 'send-space',
    'set-preferences', 'subscribe', 'unbookmark', 'unsubscribe', 'use-backup', 'withdraw-article',
    'discuss', 'reply-discussion', 'withdraw-discussion-post', 'watch-article', 'watch-discussion',
    'drop-discussion-watch', 'set-discussion-alerts', 'mark-discussion', 'mark-revision', 'article-access',
    'withdraw-message', 'block', 'unblock', 'write-draft', 'draft-access',
    'resolve-chat', 'propose-record', 'approve-record', 'withdraw-record',
    'set-dm-retention',
    'expire-promise', 'post-issue', 'edit-issue', 'close-issue', 'reopen-issue', 'comment-issue',  # 100–105
    'create-clause', 'edit-clause', 'delete-clause', 'make-promise', 'withdraw-promise',
    'fulfil-promise', 'attach-promise', 'detach-promise', 'back-promise', 'confirm-delivery',
    'unwatch-article',
    'define-relation', 'relate', 'withdraw-assertion',
    'register-question',
    'introduce', 'meet', 'decline-invite',
)
ACTION = {name: index for index, name in enumerate(ACTIONS)}
ACCOUNT = ('wallet', 'reward', 'deposit', 'bounty', 'issuance', 'public_fund', 'budget', 'official_reward', 'promise')
TRANSFER = {0: 'fund', 1: 'return', 2: 'lock', 3: 'pay', 4: 'grant', 7: 'ubi', 8: 'gift', 9: 'sponsor',
            10: 'sponsor_refund', 11: 'release_budget', 12: 'bounty_fund', 13: 'bounty_pay', 14: 'bounty_refund',
            15: 'seed_fund', 16: 'allocate', 17: 'reserve', 18: 'honour', 19: 'release'}
TRANSFER_CODE = {name: code for code, name in TRANSFER.items()}
CREDENTIAL = ('login', 'recovery')
SCOPE = ('social', 'trade', 'dismissed')
OFFER = ('invite', 'maintain', 'backup')
RULE = ('survey', 'majority')
CHOICE = ('yes', 'no', 'abstain')


def label(column, names):
    """SQL projection for static codebooks, not user input. Preserve NULL on outer joins."""
    cases = ' '.join(f"WHEN {i} THEN '{name}'" for i, name in enumerate(names))
    return f'CASE {column} {cases} END'
