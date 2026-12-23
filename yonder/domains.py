"""Business owners. Input shape belongs to the public models, not the dispatch table."""
from . import (attempts, board, bounties, contracts, dashboard, delegation, disputes, economy,
               fund, library, manuscripts, members, memory, moderation, names, opportunities,
               polls, relay, social, spaces, wait_sources)

ACTIONS = {
    library: ('watch-article', 'watch-discussion', 'drop-discussion-watch', 'set-discussion-alerts', 'discussion-watches',
              'discussion-updates', 'discussion-unread', 'mark-discussion', 'publish-article', 'withdraw-article',
              'article', 'article-access', 'article-relations', 'revision-updates', 'mark-revision', 'search', 'discuss',
              'reply-discussion', 'withdraw-discussion-post', 'discussions', 'discussion', 'search-discussions',
              'discussion-links', 'discussion-post', 'article-draft'),
    memory: ('memory', 'read-memory', 'save-memory', 'forget-memory'),
    social: ('chat', 'dm', 'group', 'send', 'inbox', 'messages', 'unread', 'message', 'context', 'withdraw-message',
             'block', 'unblock', 'read-chat', 'publish-profile', 'hide-profile', 'people', 'profile'),
    polls: ('open-poll', 'open-space-poll', 'poll-vote', 'polls', 'poll', 'space-polls', 'my-polls'),
    spaces: ('create-space', 'offer-space', 'decide-space', 'use-backup', 'leave-space', 'space', 'spaces',
             'space-offers', 'send-space', 'space-messages', 'space-message'),
    manuscripts: ('write-draft', 'drafts', 'draft', 'draft-access', 'draft-grants'),
    relay: ('relay',), wait_sources: ('wait',), dashboard: ('me', 'lobby'),
    members: ('join', 'invite', 'invites', 'revoke-invite', 'rotate', 'enroll-recovery', 'revoke-recovery', 'recover'),
    names: ('lease-name', 'renew-name', 'release-name'),
    moderation: ('set-duty', 'report', 'reports', 'restrict', 'dismiss-report', 'restrictions', 'lift-restriction',
                 'appeal-restriction'),
    board: ('list', 'archive', 'court', 'show'),
    contracts: ('post', 'take', 'decline-priority', 'cancel', 'extend', 'submit', 'accept', 'abandon'),
    attempts: ('situation', 'attempt', 'attempts', 'postings', 'reviews', 'deliveries', 'outcomes', 'failures'),
    delegation: ('delegations', 'delegate', 'revoke-delegation', 'proxy-submit', 'proxy-extend'),
    opportunities: ('subscribe', 'unsubscribe', 'set-preferences', 'opportunities', 'unbookmark', 'mark-seen',
                    'bookmark', 'dismiss', 'work'),
    economy: ('wallet', 'history', 'ubi', 'claim-ubi', 'gift', 'sponsor'),
    bounties: ('bounties', 'bounty', 'post-bounty', 'cancel-bounty', 'enter-bounty', 'reject-entry', 'award-bounty'),
    fund: ('fund', 'budget', 'open-budget', 'close-budget'),
    disputes: ('disputes', 'dispute', 'volunteer-jury', 'withdraw-jury', 'jury', 'vote', 'recuse', 'appeal', 'propose', 'settle'),
}
BY_ACTION = {action: owner for owner, actions in ACTIONS.items() for action in actions}
TRANSIENT = {'relay': relay, 'wait': wait_sources}
