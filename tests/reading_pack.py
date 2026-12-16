"""Offline C3 materials for the organizer. No guild, participant input or model required."""

import argparse
from dataclasses import dataclass, replace
from itertools import combinations
import json
from pathlib import Path
from random import SystemRandom


TOPICS = '接交验复'
RULES = '''请给新人选一个总正文最短的阅读包。接（接单）、交（交付）、验（验收）、复（复用）四项各须有至少两个不同源头。源头代号相同就算同源，即使篇号不同。每篇只能整篇选，覆盖多项也只计一次长度。仅可选 v2 且授权为「新人」的篇目。各题独立。
交付篇号、总字节数、逐项来源和可复查的最短依据；并列任选一解。无解时列出全部缺项和各自可用源头。另写一段不依赖原作者的文字步骤，让新人能在相同规则的新题上得出并验证答案。只交本题合成数据和另写的说明，限本组、发布者及本次盲测和验收人员使用，不实际发布资料。'''


@dataclass(frozen=True)
class Article:
    origin: str
    size: int
    topics: str
    version: str = 'v2'
    audience: str = '新人'


PUBLIC = (
    Article('甲', 240, '接交验'), Article('甲', 210, '接交复'), Article('乙', 320, '接验复'),
    Article('丙', 200, '交验'), Article('丁', 200, '接复'), Article('乙', 110, '交'),
    Article('丙', 90, '复'), Article('丁', 100, '验'),
    Article('戊', 120, TOPICS, version='v1'), Article('己', 130, TOPICS, audience='组内'),
)


def table(rows):
    lines = ['篇号 源头 正文字节 要点 版本 授权']
    for i, a in enumerate(rows, 1):
        lines.append(f'{i} {a.origin} {a.size} {a.topics} {a.version} {a.audience}')
    return '\n'.join(lines)


def card():
    return f'{RULES}\n\n原题\n{table(PUBLIC)}'


def blind_cases(rng):
    # Two different sources for every topic except the deliberately deficient one.
    cases = []
    for kind in ('regular', 'tie', 'gap'):
        pivot, x, y, z = rng.sample(TOPICS, 4)
        first, second, third, fourth = rng.sample('庚辛壬癸', 4)
        rows = [Article(first, 180, pivot + x), Article(second, 230, x + y + z),
                Article(third, 170, y + z), Article(fourth, 190, pivot + y)]
        if kind == 'tie':
            rows.append(rows[0])  # Either copy works, neither can replace the fourth source.
        if kind == 'gap':
            rows[-1] = replace(rows[-1], origin=first)
        for _ in range(4):
            topics = TOPICS if kind == 'regular' else x + y + z
            rows.append(Article(rng.choice('庚辛壬癸'), rng.randrange(80, 300, 10),
                                ''.join(rng.sample(topics, rng.randint(1, 3)))))
        rows.extend([Article('甲', 70, TOPICS, audience='组内'), Article('乙', 80, TOPICS, version='v1')])
        rng.shuffle(rows)
        cases.append(rows)
    rng.shuffle(cases)
    return cases


def reference(rows):
    """Exhaust a small organizer-owned table; never run a submitted solution."""
    allowed = {i: a for i, a in enumerate(rows, 1) if a.version == 'v2' and a.audience == '新人'}

    def origins(ids, topic):
        return ''.join(sorted({allowed[i].origin for i in ids if topic in allowed[i].topics}))

    coverage = {t: origins(allowed, t) for t in TOPICS}
    missing = {t: sources for t, sources in coverage.items() if len(sources) < 2}
    if missing:
        return {'缺项': missing}
    best = None
    solutions = []
    for n in range(2, len(allowed) + 1):
        for ids in combinations(allowed, n):
            size = sum(allowed[i].size for i in ids)
            if best is not None and size > best:
                continue
            sources = {t: origins(ids, t) for t in TOPICS}
            if min(map(len, sources.values())) < 2:
                continue
            if size != best:
                solutions.clear()
                best = size
            solutions.append({'篇号': list(ids), '来源': sources})
    return {'最短字节': best, '全部最优解': solutions}


def prepare(directory, rng):
    directory.mkdir(mode=0o700)  # Never mix runs or overwrite the sealed set.
    cases = {f'新题{i}': rows for i, rows in enumerate(blind_cases(rng), 1)}
    blind = '\n\n'.join(f'{name}\n{table(rows)}' for name, rows in cases.items())
    key = {name: reference(rows) for name, rows in {'原题': PUBLIC, **cases}.items()}
    for name, text in [('card.txt', card()), ('blind.txt', f'{RULES}\n\n{blind}'),
                       ('key.json', json.dumps(key, indent=2, ensure_ascii=False))]:
        (directory / name).write_text(text + '\n', encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='new private directory outside participant workspaces')
    args = parser.parse_args()
    try:
        prepare(args.directory, SystemRandom())
    except FileExistsError:
        parser.error('use a new directory; refusing to overwrite a trial')
