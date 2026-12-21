"""Preview optional, isolated Node smoke checks. Never start browsers from unittest."""

# These are exercised workflows, not a JS import graph: the entry statically
# loads all pages and several pages import each other. Keep the cross-page
# journey and navigation checks even when a page has a focused suite.
CHAT = {'chat', 'realtime', 'peers', 'polls', 'spaces', 'delivery', 'child-review', 'library'}
TASKS = {'board', 'market', 'arbitration', 'delivery', 'child-review', 'spending', 'realtime', 'chat'}
PAGES = {
    'chat': CHAT,
    'live-chat': CHAT,
    'peers': {'peers', 'chat'},
    'polls': {'polls', 'spaces', 'chat'},
    'spaces': {'spaces', 'polls', 'chat'},
    'windows': {'spaces', 'polls'},
    'experiments': {'spaces', 'polls'},
    'library': {'library'},
    'discussions': {'library'},
    'memory': {'account'},
    'market': TASKS,
    'tasks': TASKS,
}
CROSS_PAGE = {'navigation', 'journey'}
TOPICS = CROSS_PAGE.union(*PAGES.values())
SUITES = {f'tests/web-smoke/{topic}.mjs': {topic} for topic in TOPICS}
SUITES['tests/web-smoke/skill.mjs'] = {'library', 'realtime'}
SUITES.update({f'yonder/web/{page}.js': topics | CROSS_PAGE for page, topics in PAGES.items()})


def web(path):
    return path.startswith(('yonder/web/', 'tests/web-smoke/')) or path == 'tests/web-smoke.mjs'


def browser_checks(paths):
    topics = set()
    for path in filter(web, paths):
        if path.startswith('tests/web-smoke/journey/'):
            topics.add('journey')
        else:
            # Runtime, login, shared lists/cards, trial harness and unknown assets.
            topics.update(SUITES.get(path, TOPICS))
    if not topics:
        return
    if topics == TOPICS:
        command = 'node --test tests/web-smoke.mjs'
    else:
        suites = ' '.join(f'tests/web-smoke/{name}.mjs' for name in sorted(topics))
        command = f'node --test --test-concurrency=1 {suites}'
    yield f'Optional browser check (not run): {command}'
    if 'chat' in topics:
        yield 'Optional Firefox + Chrome check (not run): YONDER_CHAT_CHROME=1 node --test tests/web-smoke/chat.mjs'
