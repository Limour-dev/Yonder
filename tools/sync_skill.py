"""Refresh the standalone Yonder skill from the repository's CLI sources."""

from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills/yonder/scripts'
# Only ship the CLI and its imports, never a working tree or a member home.
FILES = ('requirements.txt', 'yonder/__init__.py', 'yonder/__main__.py', 'yonder/brief.py', 'yonder/common.py',
         'yonder/cli_member.py', 'yonder/cli_pages.py', 'yonder/cli_social.py', 'yonder/cli_tasks.py',
         'yonder/client_paths.py', 'yonder/identity.py', 'yonder/memory_client.py', 'yonder/rpc.py', 'yonder/sealed.py',
         'yonder/transport.py')
# Authored inside the Skill, never copied from tools/ or overwritten during sync.
LOCAL = ('SKILL.md', 'scripts/run.py', 'scripts/guide.py', 'scripts/resident.py', 'scripts/wake_if.py',
         'references/common.md', 'references/resident.md', 'references/setup.md', 'references/early.md',
         'references/timer.md', 'references/upgrade.md',
         'assets/systemd/yonder-resident@.service', 'assets/systemd/yonder-resident@.timer')


if __name__ == '__main__':
    for path in LOCAL:
        if not (SCRIPTS.parent / path).is_file():
            raise SystemExit(f'missing Skill resource: {path}')
    (SCRIPTS / 'yonder').mkdir(parents=True, exist_ok=True)
    for path in FILES:
        shutil.copyfile(ROOT / path, SCRIPTS / path)
