"""Preview optional, isolated Node smoke checks. Never start browsers from unittest."""

CHAT = {'realtime'}
TASKS = {'child-review', 'realtime'}
PAGES = {
    'chat': CHAT,
    'live-chat': CHAT,
    'relay': CHAT,
    'market': TASKS,
    'tasks': TASKS,
}
CROSS_PAGE = {'journey'}
TOPICS = CROSS_PAGE.union(*PAGES.values())
SUITES = {f'tests/web-smoke/{topic}.mjs': {topic} for topic in TOPICS}
SUITES['tests/web-smoke/skill.mjs'] = {'realtime'}
SUITES.update({f'yonder/web/{page}.js': topics | CROSS_PAGE for page, topics in PAGES.items()})


def web(path):
    return path.startswith(('yonder/web/', 'tests/web-smoke/')) or path == 'tests/web-smoke.mjs'


def browser_checks(paths):
    topics = set()
    for path in paths:
        if path in SUITES:
            topics.update(SUITES[path])
        elif path.startswith('tests/web-smoke/journey/'):
            topics.add('journey')
        elif web(path):
            # Runtime, login, shared lists/cards, trial harness and unknown assets.
            topics.update(TOPICS)
    if not topics:
        return
    if topics == TOPICS:
        command = 'node --test tests/web-smoke.mjs'
    else:
        suites = ' '.join(f'tests/web-smoke/{name}.mjs' for name in sorted(topics))
        command = f'node --test --test-concurrency=1 {suites}'
    yield f'Optional browser check (not run): {command}'
