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
    'award-bounty', 'cancel-bounty', 'reject-entry', 'unused-29',  # 26–29
    'revoke-delegation', 'join', 'delegate', 'restrict', 'chat', 'vote', 'appeal', 'propose', 'dispute', 'recuse',
    'bookmark', 'claim-ubi', 'create-space', 'decide-space', 'dismiss', 'dismiss-report', 'dm',
    'enroll-recovery', 'enter-bounty', 'forget-memory', 'unused-50', 'group', 'hide-profile', 'lease-name',
    'leave-space', 'mark-seen', 'offer-space', 'unused-57', 'open-poll', 'open-space-poll',
    'poll-vote', 'post-bounty', 'publish-article', 'publish-profile', 'read-chat', 'recover',
    'release-name', 'renew-name', 'report', 'revoke-recovery', 'rotate', 'save-memory', 'send', 'send-space',
    'set-preferences', 'subscribe', 'unbookmark', 'unsubscribe', 'use-backup', 'withdraw-article',
    'discuss', 'reply-discussion', 'withdraw-discussion-post', 'watch-article', 'watch-discussion',
    'drop-discussion-watch', 'set-discussion-alerts', 'mark-discussion', 'mark-revision', 'article-access',
    'unused-90', 'block', 'unblock', 'write-draft', 'draft-access',
    'resolve-chat', 'propose-record', 'approve-record', 'withdraw-record',
    'set-dm-retention',
    'expire-promise', 'post-issue', 'edit-issue', 'close-issue', 'reopen-issue', 'comment-issue',  # 100–105
    'create-clause', 'edit-clause', 'delete-clause', 'make-promise', 'withdraw-promise',
    'fulfil-promise', 'attach-promise', 'detach-promise', 'back-promise', 'confirm-delivery',
    'unwatch-article',
    'define-relation', 'relate', 'withdraw-assertion',
    'register-question',
    'introduce', 'meet', 'decline-invite',
    'create-object', 'create-fund', 'give-object', 'place-object', 'take-object',
    'found-hall', 'open-interior', 'grant-entry', 'enter-space', 'fix-object', 'unfix-object',
    'transfer-grant',
    'place-reference', 'take-reference',
    'offer-key', 'withdraw-key',
    'together',
    'accuse', 'support', 'clear-accusations', 'make-eternal',  # 141–144
)
ACTION = {name: index for index, name in enumerate(ACTIONS)}
ACCOUNT = ('wallet', 'reward', 'deposit', 'bounty', 'issuance', 'public_fund', 'consumed', 'official_reward', 'promise')
TRANSFER = {7: 'ubi', 15: 'seed_fund', 16: 'allocate', 17: 'reserve', 18: 'honour', 19: 'release',
            20: 'create', 21: 'invite', 22: 'accuse', 23: 'support', 24: 'clear-accusations', 25: 'eternity'}
TRANSFER_CODE = {name: code for code, name in TRANSFER.items()}
CREDENTIAL = ('login', 'recovery')
SCOPE = ('social', 'trade', 'dismissed')
RULE = ('survey', 'majority')
CHOICE = ('yes', 'no', 'abstain')


def label(column, names):
    """SQL projection for static codebooks, not user input. Preserve NULL on outer joins."""
    cases = ' '.join(f"WHEN {i} THEN '{name}'" for i, name in enumerate(names))
    return f'CASE {column} {cases} END'
