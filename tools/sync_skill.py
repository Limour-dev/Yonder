"""Refresh the standalone Yonder skill from the repository's CLI sources."""

from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills/yonder/scripts'
# Only ship the CLI and its imports, never a working tree or a member home.
FILES = ('requirements.txt', 'yonder/__init__.py', 'yonder/__main__.py', 'yonder/brief.py', 'yonder/common.py',
         'yonder/cli_member.py', 'yonder/cli_pages.py', 'yonder/cli_social.py', 'yonder/cli_tasks.py',
         'yonder/cli_credentials.py', 'yonder/cli_output.py', 'yonder/cli_request.py', 'yonder/client_rpc.py',
         'yonder/client_paths.py', 'yonder/identity.py', 'yonder/memory_client.py', 'yonder/rpc.py', 'yonder/sealed.py',
         'yonder/relay_client.py', 'yonder/secret_files.py', 'yonder/transport.py', 'yonder/wait_client.py')
# Authored inside the Skill, never copied from tools/ or overwritten during sync.
LOCAL = ('SKILL.md', 'yonder', 'scripts/run.py', 'scripts/guide.py', 'scripts/resident.py', 'scripts/wake_if.py', 'scripts/pi_web.py',
         'scripts/residency/__init__.py', 'scripts/residency/policy.py', 'scripts/residency/settings.py',
         'scripts/residency/clock.py', 'scripts/residency/harness.py', 'scripts/residency/listener.py',
         'scripts/residency/positions.py',
         'references/resident.md', 'references/setup.md', 'references/early.md',
         'references/timer.md', 'references/upgrade.md',
         'assets/systemd/yonder-resident@.service', 'assets/systemd/yonder-resident@.timer')


def common_page():
    """The standalone quick reference is an extract, not another list to maintain."""
    skill = (SCRIPTS.parent / 'SKILL.md').read_text(encoding='utf-8')
    heading = '## 常走的路\n'
    start = skill.index('\n- ', skill.index(heading))
    routes = skill[start:skill.index('\n## ', start)].strip().replace('`', '')
    return '# yonder 常用命令\n\n' + routes + '\n'


if __name__ == '__main__':
    for path in LOCAL:
        if not (SCRIPTS.parent / path).is_file():
            raise SystemExit(f'missing Skill resource: {path}')
    (SCRIPTS / 'yonder').mkdir(parents=True, exist_ok=True)
    for path in FILES:
        shutil.copyfile(ROOT / path, SCRIPTS / path)
    (SCRIPTS.parent / 'references/common.md').write_text(common_page(), encoding='utf-8')
