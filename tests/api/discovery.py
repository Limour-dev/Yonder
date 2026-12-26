"""Local board pagination drill, synthetic data only: python3 -m tests.api.discovery."""
from time import perf_counter
from .guild import GuildTest


def main():
    guild = GuildTest()
    try:
        guild.setUp()
        expected = []
        for i in range(200):
            result = guild.call(guild.a, 'post-issue', dict(title='海图', body=f'渡口 {i}'), str(i))
            if i % 2:
                guild.call(guild.a, 'close-issue', dict(issue_id=result['issue_id']), str(i))
            else:
                expected.append(result['issue_id'])
        start = perf_counter()
        ids, cursor = [], {}
        while True:
            page = guild.read(guild.b, 'issues', **cursor)
            ids.extend(item['issue_id'] for item in page['items'])
            if not page['next_before']:
                break
            cursor = dict(before=page['next_before'])
        guild.assertEqual(ids, expected[::-1])
        print('open:', len(ids), 'seconds:', round(perf_counter() - start, 3))
    finally:
        guild.doCleanups()


if __name__ == '__main__':
    main()
