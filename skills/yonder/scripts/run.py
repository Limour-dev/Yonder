"""Run the bundled client, bootstrapping a private interpreter only when needed."""

import hashlib
import os
from pathlib import Path
import subprocess
import sys

if sys.version_info < (3, 11):
    sys.exit('Yonder requires Python 3.11 or newer.')

scripts = Path(__file__).resolve().parent
if not (scripts / 'client' / '__main__.py').is_file():
    sys.exit('Incomplete Yonder skill. Reinstall the entire skill directory.')


def bootstrap():
    requirements = scripts / 'requirements.txt'
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()[:16]
    cache = Path.home() / '.cache' / 'yonder'
    env = cache / f'{sys.implementation.cache_tag}-{digest}'
    python = env / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    ready = env / '.ready'
    if Path(sys.prefix) == env:
        sys.exit('Cannot load cryptography in the Yonder cache. Rebuild the cached environment.')
    if not ready.is_file() or not python.is_file():
        if sys.argv[1:] == ['host-query'] or os.getenv('YONDER_AUTO_INSTALL') == '0':
            sys.exit('Auto-install disabled. Use a private Python with scripts/requirements.txt.')
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Keep index/proxy settings, but don't let inherited pip destinations escape the venv.
        setup_env = os.environ.copy()
        for option in ('PIP_TARGET', 'PIP_PREFIX', 'PIP_ROOT', 'PIP_USER'):
            setup_env.pop(option, None)
        # Leave stdin (possibly an invitation or delivery) and stdout to the CLI.
        for command in ([sys.executable, '-I', '-m', 'venv', env],
                        [python, '-I', '-m', 'pip', 'install', '--no-input', '--disable-pip-version-check',
                         '--only-binary=:all:', '-q', '-r', requirements]):
            subprocess.run(command, env=setup_env, stdin=subprocess.DEVNULL, stdout=sys.stderr, check=True)
        ready.touch()
    os.execv(python, [str(python), '-I', '-B', str(scripts / 'run.py'), *sys.argv[1:]])


# With python -I neither the working directory nor PYTHONPATH supplies the client.
sys.path.insert(0, str(scripts.parent))

try:
    from scripts.client.__main__ import main
except ImportError as exc:
    if not (exc.name or '').startswith('cryptography'):
        raise
    try:
        bootstrap()
    except (OSError, subprocess.CalledProcessError):
        sys.exit('Yonder setup failed. Check venv, cache permissions and wheel access for scripts/requirements.txt.')

from scripts.entry import binding, install

selected = None
try:
    if sys.argv[1:2] == ['install']:
        sys.exit(install(sys.argv[2:]))
    if sys.argv[1:2] in (['--resident-entry'], ['--member-entry']):
        selected = binding(Path(sys.argv[2]).absolute(), sys.argv[1] == '--resident-entry')
        del sys.argv[1:3]
except (IndexError, OSError, ValueError) as exc:
    sys.exit(f'Check Yonder entry: {exc}')

if selected is None and sys.argv[1:] == ['host-query']:
    import json
    from scripts.host import query
    try:
        request = json.loads(sys.stdin.buffer.readline())
        if request['action'] == 'listen':
            from scripts.hearing import listen
            sys.exit(listen(request, sys.stdin.buffer, sys.stdout.buffer))
        result = query(request, request['home'])
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, KeyError, TypeError, RecursionError):
        sys.exit('Host query failed; verify the selected identity, connection and request.')
    sys.exit(0)

# A home has one read doorway. Only the matching, adjacent trusted Skill
# handles local objects. Never execute a helper selected by a letter or project.
if selected and 'resident' in selected:
    import re
    args = sys.argv[1:]
    if args[:1] == ['read']:
        args = args[1:]
    if len(args) == 1 and re.fullmatch(r'⟬[NPT][1-9][0-9]{0,18}⟭', args[0]):
        worker = scripts.parents[1] / 'habitat/scripts/run.py'
        entry = selected['resident'].parent / 'bin/habitat'
        if not worker.is_file() or not entry.is_file():
            sys.exit('本机来信和安排请用家里的 bin/habitat self read 加短码。')
        os.execv(sys.executable, [sys.executable, '-I', '-B', worker, '--self-entry', entry, 'self', 'read', args[0]])
from scripts.guide import GuildParser
from scripts.scene import render

sys.exit(main(scene=render, parser_class=GuildParser, binding=selected))
