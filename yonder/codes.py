"""Persistent SQLite codes. Gaps are retired; never renumber or reuse them.

SQL uses literal codes, including in partial indexes. Keep wire names out of
indexed columns. 0 and 1 require no payload bytes in SQLite records.
"""

ACTIONS = {
    0: 'seed-fund', 19: 'invite', 20: 'revoke-invite', 31: 'join',
    41: 'claim-ubi', 42: 'create-space', 47: 'enroll-recovery', 49: 'forget-memory',
    51: 'group', 52: 'hide-profile', 53: 'lease-name', 54: 'leave-space',
    58: 'open-poll', 59: 'open-space-poll', 60: 'poll-vote', 62: 'publish-article',
    64: 'read-chat', 65: 'recover', 66: 'release-name', 67: 'renew-name',
    69: 'revoke-recovery', 70: 'rotate', 71: 'save-memory', 72: 'send',
    83: 'watch-article', 88: 'mark-revision', 89: 'article-access',
    91: 'block', 92: 'unblock', 93: 'write-draft', 94: 'draft-access',
    95: 'resolve-chat', 96: 'propose-record', 97: 'approve-record', 98: 'withdraw-record',
    99: 'set-dm-retention', 100: 'expire-promise', 101: 'post-issue', 103: 'close-issue',
    106: 'create-clause', 107: 'edit-clause', 108: 'delete-clause', 109: 'make-promise',
    110: 'withdraw-promise', 111: 'fulfil-promise', 112: 'attach-promise', 113: 'detach-promise',
    114: 'back-promise', 115: 'confirm-delivery', 116: 'unwatch-article',
    117: 'define-relation', 118: 'relate', 120: 'register-question',
    121: 'introduce', 122: 'meet', 123: 'decline-invite', 124: 'create-object',
    125: 'create-fund', 126: 'give-object', 127: 'place-object', 128: 'take-object',
    129: 'found-hall', 130: 'open-interior', 131: 'grant-entry', 132: 'enter-space',
    133: 'fix-object', 134: 'unfix-object', 135: 'transfer-grant',
    136: 'place-reference', 137: 'take-reference', 138: 'offer-key', 139: 'withdraw-key',
    140: 'together', 141: 'accuse', 142: 'support', 143: 'clear-accusations', 144: 'make-eternal',
}
ACTION = {name: code for code, name in ACTIONS.items()}
ACCOUNT = {0: 'wallet', 4: 'issuance', 5: 'public_fund', 6: 'consumed', 8: 'promise'}
TRANSFER = {7: 'ubi', 15: 'seed_fund', 16: 'allocate', 17: 'reserve', 18: 'honour', 19: 'release',
            20: 'create', 21: 'invite', 22: 'accuse', 23: 'support', 24: 'clear-accusations', 25: 'eternity'}
TRANSFER_CODE = {name: code for code, name in TRANSFER.items()}
CREDENTIAL = {0: 'login', 1: 'recovery'}
RULE = ('survey', 'majority')
CHOICE = ('yes', 'no', 'abstain')
