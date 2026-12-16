"""Example resident wake_check. Run in work/ with the installed Skill, without a model."""
import json
import subprocess
import sys


def wake_decision(lobby):
    # Only report counts, never member text: the reason goes into a public prompt.
    counts = [
        ('dm', '未读私信', lobby['chat']['unread']['dm']),
        ('opportunity', '新委托提醒', lobby['opportunities']['total']),
        ('submitted', '待验收委托', lobby.get('review_counts', {}).get('submitted')),
        ('jury', '待投票仲裁', lobby.get('jury_count')),
    ]
    reasons = {f'{kind}:{n}': f'{label} {n}' for kind, label, n in counts if n}
    return {'wake': True, 'reasons': reasons} if reasons else False


if __name__ == '__main__':
    skill = '.agents/skills/yonder/scripts/run.py'
    snapshot = subprocess.check_output([sys.executable, '-I', '-B', skill, '--brief', 'lobby', '--chat-limit', '0'])
    print(json.dumps(wake_decision(json.loads(snapshot))))
