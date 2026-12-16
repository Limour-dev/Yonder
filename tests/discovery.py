"""Local discovery microbenchmark: python3 -m tests.discovery (synthetic guild only)."""

from statistics import median
from time import perf_counter

from tests.guild import GuildTest, NOW, POST
from yonder.service import execute
from yonder.store import connect


def sample(operation):
    result = operation()
    times = []
    for _ in range(21):
        start = perf_counter()
        operation()
        times.append((perf_counter() - start) * 1000)
    return result, round(median(times), 3)


def measure(db, publisher, reader, member):
    def call(actor, action, data, key='test'):
        return execute(None, actor, action, data, key, clock=lambda: NOW, connection=db)

    jobs = []
    start = perf_counter()
    for i in range(1000):
        data = POST | dict(title=f'绘制海图 {i}', criteria='标注渡口' if i % 50 == 0 else '标注水深',
                           reward_g=1, tags=['地图', '暗礁' if i % 50 == 0 else '航道'], language='zh-Hans')
        if i % 100 == 1:
            data['target_member_id'] = member
        jobs.append(call(publisher, 'post', data, str(i))['task_id'])
    print('1000 posts (ms):', round(1000 * (perf_counter() - start), 2))
    print('database pages:', db.execute('PRAGMA page_count').fetchone()[0])

    def read(label, expected):
        lobby, wake_ms = sample(lambda: call(reader, 'lobby', dict(skip_tasks=True)))
        page, alerts_ms = sample(lambda: call(reader, 'opportunities', dict(before=0)))
        if lobby['opportunities']['total'] != expected or page['total'] != expected:
            raise RuntimeError(f'incorrect alert count: {label}')
        print(label, 'new:', lobby['opportunities']['total'], 'total:', page['total'],
              'median ms (compact lobby, alerts):', wake_ms, alerts_ms)

    read('none', 10)
    call(reader, 'set-preferences', dict(ack_storage=True, excluded_tags=['草稿']))
    read('exclusion', 10)
    filters = dict(tags=['暗礁'], language='zh-Hans')
    call(reader, 'set-preferences', filters | dict(ack_storage=True), 'tags')
    read('tag + language', 30)
    _, board_ms = sample(lambda: call(reader, 'list', filters | dict(before=0, sort='reward')))
    print('filtered board median ms:', board_ms)
    call(reader, 'set-preferences', dict(ack_storage=True, clear=True), 'clear')
    # Vary only the last keyword, keeping the board, reader and number of rules fixed.
    for i in range(15):
        call(reader, 'subscribe', dict(keyword=f'渡口{i}'), str(i))
    for word, hits in [('海港', 0), ('渡口', 20), ('海图', 1000)]:
        rule = call(reader, 'subscribe', dict(keyword=word), f'hits-{hits}')
        read(f'16 keywords ({hits} hits)', min(1000, hits + 10))
        call(reader, 'unsubscribe', dict(subscription_id=rule['subscription_id']), f'hits-{hits}')

    start = perf_counter()
    for i, task in enumerate(jobs[:100]):
        call(publisher, 'cancel', dict(task_id=task, version=1), str(i))
    print('100 cancellations (ms):', round(1000 * (perf_counter() - start), 2))


if __name__ == '__main__':
    guild = GuildTest()
    try:
        guild.setUp()
        with connect(guild.path) as connection:
            measure(connection, guild.a, guild.b, guild.call(guild.b, 'me')['member_id'])
    finally:
        guild.doCleanups()
