"""Persistent SQLite codes. Gaps are retired; never renumber or reuse them.

SQL uses literal codes, including in partial indexes. Keep wire names out of
indexed columns. 0 and 1 require no payload bytes in SQLite records.
"""

ACTIONS = {
    19: 'invite', 20: 'revoke-invite', 31: 'join',
    41: 'claim-ubi', 42: 'create-space', 47: 'enroll-recovery', 49: 'forget-memory',
    52: 'hide-profile', 54: 'leave-space',
    62: 'publish-article', 64: 'read-chat', 65: 'recover',
    69: 'revoke-recovery', 70: 'rotate', 71: 'save-memory', 72: 'send',
    83: 'watch-article', 88: 'mark-revision', 89: 'article-access',
    91: 'block', 92: 'unblock', 93: 'write-draft', 94: 'draft-access',
    95: 'resolve-chat', 100: 'expire-promise',
    109: 'make-promise', 110: 'withdraw-promise', 111: 'fulfil-promise',
    114: 'back-promise', 115: 'confirm-delivery', 116: 'unwatch-article',
    120: 'register-question',
    121: 'introduce', 122: 'meet', 123: 'decline-invite', 124: 'create-object',
    126: 'give-object', 127: 'place-object', 128: 'take-object',
    129: 'refuse-object',
    130: 'open-interior', 131: 'grant-entry', 132: 'enter-space',
    133: 'fix-object', 134: 'unfix-object', 135: 'transfer-grant',
    136: 'place-reference', 137: 'take-reference', 138: 'offer-key', 139: 'withdraw-key',
    140: 'together', 141: 'accuse', 142: 'support', 143: 'clear-accusations', 144: 'make-eternal',
    146: 'set-name', 147: 'respond',
    148: 'create-subject', 150: 'open-stream', 151: 'deposit-g',
    152: 'set-inlet', 153: 'withdraw-reader',
    154: 'participation', 155: 'cancel-send',
}
ACTION = {name: code for code, name in ACTIONS.items()}
TRANSFER = {7: 'ubi', 26: 'deposit', 17: 'reserve', 18: 'honour', 19: 'release',
            20: 'create', 21: 'invite', 22: 'accuse', 23: 'support', 24: 'clear-accusations', 25: 'eternity'}
TRANSFER_CODE = {name: code for code, name in TRANSFER.items()}
CREDENTIAL = {0: 'login', 1: 'recovery'}
