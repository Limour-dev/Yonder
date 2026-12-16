"""Example resident wake_check. Run in work/ with the installed Skill, without a model."""
import json
import subprocess
import sys


def wake_decision(lobby):
    # Only report counts, never member text: the reason goes into a public prompt.
    counts = {
        '未读私信': lobby['chat']['unread']['dm'],
        '新委托提醒': lobby['opportunities']['total'],
        '待验收委托': lobby.get('review_counts', {}).get('submitted'),
        '待投票仲裁': lobby.get('jury_count'),
    }
    reason = '，'.join(f'{label} {n}' for label, n in counts.items() if n)
    return {'wake': True, 'reason': reason} if reason else False


if __name__ == '__main__':
    skill = '.agents/skills/yonder/scripts/run.py'
    snapshot = subprocess.check_output([sys.executable, '-I', '-B', skill, '--brief', 'lobby', '--chat-limit', '0'])
    print(json.dumps(wake_decision(json.loads(snapshot))))
