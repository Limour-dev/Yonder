"""Optional resident wake_check using the adjacent Skill client, without a model."""
import json
from pathlib import Path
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
    if any(n is not None and (type(n) is not int or n < 0) for _, _, n in counts):
        raise ValueError('invalid lobby count')
    reasons = {f'{kind}:{n}': f'{label} {n}' for kind, label, n in counts if n}
    if lobby['chat'].get('dm_event') and counts[0][2]:
        reasons['dm:' + lobby['chat']['dm_event']] = reasons.pop(f'dm:{counts[0][2]}')
    return {'wake': True, 'reasons': reasons} if reasons else False


if __name__ == '__main__':
    skill = Path(__file__).resolve().with_name('run.py')
    snapshot = subprocess.check_output([sys.executable, '-I', '-B', skill, '--brief', 'lobby', '--chat-limit', '0'])
    print(json.dumps(wake_decision(json.loads(snapshot))))
