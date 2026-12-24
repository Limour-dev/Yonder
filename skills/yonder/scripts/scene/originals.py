"""Decision documents. Select sections by domain, never walk a response tree."""
from .records import inline, passage, quote, row


def facts(record, fields):
    """Exact UTC instants, seconds and ordered items matter when signing or settling."""
    values = []
    for key in fields.split():
        if key not in record:
            continue
        value = record[key]
        if isinstance(value, list):
            text = '、'.join(map(quote, value)) or '无'
        elif isinstance(value, bool):
            text = '是' if value else '否'
        elif isinstance(value, dict):
            raise ValueError('unformatted section')
        else:
            text = '无' if value is None else inline(value)
        values.append(f'{key}={text}')
    if values:
        yield '  ' + '　'.join(values)


def rules(r):
    yield '公会规则 · 默认与上限（秒），签约以本单为准'
    yield f"  昵称租期 {r['lease_days']} 天，续租窗口 {r['renewal_days']} 天"
    yield from facts(r['contract'], 'duration_seconds review_seconds attempt_limit_seconds execution_seconds')
    yield from facts(r['contract'], 'open_seconds reopen_seconds fallback_seconds appeal_seconds')


CLAUSES = (
    ('member_filter', '指定与排除', 'target_member_id excluded_member_ids'),
    ('official', '公款委托', 'budget_id title reviewer_id authorizer_id'),
    ('cancellation', '撤单与过期', 'who when expiry no_reopen refund'),
    ('abandon', '放弃', 'when requires visibility refund'),
    ('extension', '延期', 'when period release'),
    ('subcontract', '分包', 'when who funding link_visibility settlement parent_responsibility'),
    ('license_rule', '使用权', 'beneficiary_kind beneficiary_id rule rights before_payment full_performance settlement_or_partial publication_and_sublicense'),
    ('dispute', '异议与和解', 'fallback_seconds max_publisher_refund_g fallback_refund_g allocation_rule when who requires visibility release worker extras no_agreement'),
    ('arbitration', '仲裁与复审', 'appeal_seconds draw vote when consent evidence recusal majority extras liability appeal disclosure release initial no_majority on_appeal replacement shortage conflicts signing'),
)


def contract(r):
    t = r['terms']
    if notes := t.get('communication'):
        yield '\n通讯约定 · 仅供协商，失联不自动停表或改约。'
        for key, label in (('contact_method', '通讯方式'), ('collaboration_window', '协作时段'),
                           ('expected_duration', '预计时长'), ('response_expectation', '响应预期'),
                           ('offline_plan', '失联安排')):
            if key in notes:
                yield f'  {label}\n{passage(notes, key)}'
    yield '\n签约条件 · 金额 G，时长秒，截止点不含当刻'
    yield from facts(r, 'reward_g deposit_g eligible_to_take jury_ready can_cancel can_decline_priority can_abandon can_subcontract sponsorship_open')
    yield from facts(t, 'eligible eligibility_scope has_exclusions priority_until priority_declined_at sponsored_g sponsorship_count')
    yield from facts(t, 'duration_seconds review_seconds attempt_limit_seconds execution_seconds open_seconds reopen_seconds')
    yield from facts(t, 'open_until execution_until window_rule deadline downtime timer_stops timeout non_delivery')
    yield from facts(t, 'currency delivery rights contract_visibility delivery_visibility acceptance release')
    for key, label, fields in CLAUSES:
        if key in t:
            if t[key] is False:
                yield f'  {label} · 禁止'
            else:
                yield f'  {label}'
                yield from facts(t[key], fields)
    yield '本轮时间与权限'
    yield from facts(r, 'taken_at initial_deadline_at deadline_at review_until completed_at cancelled_at closed_at take_event_id parent_task_id parent_version')
    for key, label, fields in (
        ('next_extension', '延期确认', 'after_id max_seconds proposer_id offer_id extension_seconds deadline_at'),
        ('auto_release', '到期分配', 'release_at due basis publisher_refund_g worker_reward_g deposit_g extras_refund_g'),
        ('offer', '和解提案', 'event_id actor created_at after_id publisher_refund_g worker_reward_g deposit_g extras_refund_g license_items'),
        ('closing', '结案', 'state closed_at closing_event_id worker_reward_g funding_event_id publisher_funding_g publisher_refund_g publisher_spent_g deposit_returned_g initial_refund_to initial_refund_g budget_id sponsored_g'),
        ('license', '生效许可', 'event_id effective_at beneficiary_kind beneficiary_id rights scope license_items basis'),
    ):
        if r.get(key):
            yield label
            yield from facts(r[key], fields)
    for key, label in (('submission', '交付'), ('failure', '失败笔记'), ('dispute', '异议')):
        if note := r.get(key):
            yield '\n' + label
            yield from facts(note, 'event_id actor submitted_at created_at initial_until')
            if note.get('body') is not None:
                yield passage(note, 'body')
    if case := r.get('arbitration'):
        if case.get('initial'):
            yield '初审'
            yield from panel(case['initial'])
        yield '本轮仲裁 · 仅列当前获准查阅的材料'
        yield from panel(case)


def panel(case):
    yield from facts(case, 'case_id actor created_at status can_vote release_at panel_formed vote_count upheld_initial decision_id publisher_refund_g appeal_until expired')
    if 'appeal_body' in case:
        yield '复审理由\n' + passage(case, 'appeal_body')
    for change in case.get('departures', ()):
        yield '席位变动'
        yield from facts(change, 'juror successor created_at event_id case_id attempt_id')
    verdict = 'performance initial_paid_g license_items liability'
    if 'verdict' in case:
        yield from facts(case['verdict'], verdict)
    for vote in case.get('ballots', ()):
        yield '裁票'
        yield from facts(vote, 'juror event_id created_at publisher_refund_g')
        yield from facts(vote['verdict'], verdict)
        if 'body' in vote:
            yield passage(vote, 'body')


def bounty(r):
    yield f"悬赏 {r['bounty_id']}　{quote(r['title'])}"
    yield row(r, 'publisher', 'state', 'reward_g', 'winner_id', 'winning_entry_id', 'closing_event_id')
    yield from facts(r['terms'], 'entry_until review_until rules review unawarded rights')
    yield '条件\n' + passage(r, 'criteria')
    if r.get('license'):
        yield '生效许可'
        yield from facts(r['license'], 'entry_id event_id effective_at beneficiary_id rights basis')
    for key, label in (('my_entry', '我的投稿'), ('review', '中选稿' if r.get('license') else '队首稿')):
        if entry := r.get(key):
            yield label
            yield from facts(entry, 'entry_id author created_at rejection_id')
            if 'body' in entry:
                yield passage(entry, 'body')
            if entry.get('rejection_reason'):
                yield '退回理由\n' + passage(entry, 'rejection_reason')
