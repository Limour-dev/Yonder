"""CLI contracts without a guild, member files, subprocesses or sockets."""
from contextlib import redirect_stderr
from io import StringIO
import os
import unittest
from unittest.mock import patch

from yonder import brief, cli_output, cli_request, cli_social, client_rpc
from yonder.__main__ import build_parser, run
from yonder.transport import TransportError


FIRST = '0000000000000001'
SECOND = '0000000000000002'


class Commands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {}, clear=True):
            cls.parser = build_parser()

    def arguments(self, *args):
        options = vars(self.parser.parse_args(args))
        for field in ('home', 'member_file', 'port', 'url', 'view'):
            del options[field]
        if options['action'] == 'live':
            cli_social.normalize_live(options)
        return options

    def rejected(self, option, *args):
        with redirect_stderr(StringIO()) as errors, self.assertRaises(SystemExit) as exc:
            self.arguments(*args)
        self.assertEqual(exc.exception.code, 2)
        self.assertIn(option, errors.getvalue().splitlines()[-1])


class Social(Commands):
    def test_article_access_requires_one_explicit_scope(self):
        args = ('article-access', FIRST, '--key', 'access')
        self.rejected('--share-with-guests', *args)
        self.rejected('--share-with-guests', *args, '--share')
        self.rejected('--guild-only', *args, '--share-with-guests', '--guild-only')

    def test_live_targets_and_wait(self):
        for args in [('show', '@a'), ('@a', 'show')]:
            options = self.arguments('live', *args, '--for', '2m', '--share-read')
            self.assertEqual(options, dict(action='live', operation='show', room_id='@a', duration_seconds=120,
                                           share_read=True, key=''))
            self.assertEqual(cli_request.live_target(options), {'room_id': '@a'})
        public = self.arguments('live', 'show', '--public')
        self.assertEqual(public, dict(action='live', operation='show', public=True, key=''))
        self.assertEqual(cli_request.live_target(public), {'public': True})
        wait = self.arguments('live', 'wait', '@a', '--reply-to', '@b')
        self.assertEqual(brief.expand_ids(wait, {'@a': FIRST, '@b': SECOND}),
                         dict(action='wait', presence=True, room_ids=[FIRST], reply_to_id=SECOND, task_ids=[],
                              space_ids=[], reset=False, timeout=30, public=False, key=''))
        with self.assertRaisesRegex(ValueError, 'read-only'):
            self.arguments('live', 'status', '@a', '--retry', 'bad')
        with self.assertRaisesRegex(ValueError, 'separate public'):
            self.arguments('live', '@a', 'show', '--public')

    def test_split_boundaries_and_structure(self):
        for body in ('文' * 1000, '🙂' * 1001, 'a' * 32768, '第一段。\n\n' + '乙' * 1100, '句子！' + 'x' * 1200):
            data = dict(room_id=FIRST, body=body, message_ids=[SECOND], reply_to_id=SECOND)
            writes = cli_request.split_send(data, 'k' * 96)
            self.assertEqual(writes, cli_request.split_send(data, 'k' * 96))
            self.assertEqual(len({k for k, _ in writes}), len(writes))
            chunks = []
            for i, (key, part) in enumerate(writes, 1):
                self.assertLessEqual(len(key), 96)
                self.assertLessEqual(len(part['body']), 1000)
                self.assertEqual(part['reply_to_id'], SECOND)
                self.assertEqual('message_ids' in part, i == len(writes))
                chunks.append(part['body'].removeprefix(f'[{i}/{len(writes)}] '))
            self.assertEqual(''.join(chunks), body)
            if len(body) == 1000:
                self.assertEqual(writes, [('k' * 96, data)])
            if body.startswith('第一'):
                self.assertEqual(chunks[0], '第一段。\n\n')
            if body.startswith('句'):
                self.assertEqual(chunks[0], '句子！')
        for raw in (b'a' * 32769, b'\x00', b'  '):
            with self.assertRaises(cli_request.InvalidRequest):
                cli_request.payload('send', dict(split=True), raw)
        for args in [('renew', '--for', '1m'), ('refuse',), ('renew', '--retry', 'key')]:
            with self.assertRaises(ValueError):
                self.arguments('live', FIRST, *args)

    def test_consent_and_conditional_body(self):
        self.assertTrue(self.arguments('discuss', '@a', '--retry', 'topic')['share_with_guild'])
        self.rejected('--share-with-space', 'poll-vote', '@a', 'yes', '--retry', 'vote')
        for reason in (False, True):
            options = self.arguments('poll-vote', '@a', 'yes', '--retry', 'vote', '--share-with-space',
                                     *(['--with-reason'] if reason else []))
            self.assertEqual(options.pop('key'), 'vote')
            action = options.pop('action')
            self.assertEqual(cli_request.needs_input(action, options), reason)
            payload = cli_request.payload(action, options, b'@a' if reason else None)
            expected = dict(poll_id='@a', choice='yes', share_with_space=True)
            self.assertEqual(payload, expected | ({'body': '@a'} if reason else {}))
        for response in ('accept', 'return', 'complete'):
            self.assertEqual(cli_request.needs_input('respond', {'response': response}), response == 'complete')

    def test_json_cannot_replace_target_or_permission(self):
        args = dict(space_id=FIRST, experiment_id=SECOND, version=1, share_with_future=True)
        raw = b'{"conditions":"a","observations":"b","sources":"c"}'
        self.assertEqual(cli_request.payload('review-experiment', args, raw),
                         args | dict(conditions='a', observations='b', sources='c'))
        for extra in (b',"space_id":"other"', b',"share_with_future":false', b',"sources":"d"', b' ' * 32768):
            with self.assertRaises(cli_request.InvalidRequest) as err:
                cli_request.payload('review-experiment', args, raw[:-1] + extra + b'}')
            self.assertEqual(err.exception.result['error'], 'invalid_experiment')

    def test_invalid_citation_before_input(self):
        for field, option in [('relation', '--relation'), ('cite_post_id', '--cite-post')]:
            with self.assertRaises(cli_request.InvalidRequest) as err:
                cli_request.needs_input('publish-article', {field: 'x'})
            self.assertEqual(err.exception.result, {'error': 'invalid_fields',
                                                    'hint': option + ' requires --cite ARTICLE_ID; nothing sent'})

    def test_unknown_live_outcome_keeps_exact_key_without_second_write(self):
        data = dict(port=1, action='live', operation='end', room_id=FIRST)
        with patch('yonder.__main__.MemberPaths.select') as select, patch.object(client_rpc, 'request') as send:
            paths = select.return_value
            paths.explicit = True
            member = paths.load.return_value
            member.connection = {}
            member.recipient.public_key.return_value.public_bytes_raw.return_value = b'fixed'
            send.side_effect = [(200, {'change_key': 'exact'}), TransportError('direct', TimeoutError())]
            self.assertEqual(run(data), (1, dict(error='client_error', reason='TimeoutError',
                                                hint='retry identical live action with --retry exact')))
            self.assertEqual([c.args[2:5] for c in send.call_args_list],
                             [('presence', {'room_id': FIRST}, ''), ('live', dict(operation='end', room_id=FIRST), 'exact')])


class Member(Commands):
    def test_lobby_join_only_without_a_member(self):
        options = self.arguments('lobby', '--join', '--chat-limit', '3')
        self.assertEqual(options.pop('action'), 'lobby')
        self.assertEqual(cli_request.lobby(options, registered=False), ('join', dict(name='', file=None), {'chat_limit': 3}))
        self.assertEqual(cli_request.lobby(options, registered=True), ('lobby', {'chat_limit': 3}, None))
        code = cli_request.invitation('abcd' * 5 + '\n')
        self.assertEqual(cli_request.join(' ', code), {'invite': 'ABCD-ABCD-ABCD-ABCD-ABCD'})
        with self.assertRaisesRegex(cli_request.InvalidRequest, 'requires --join'):
            cli_request.lobby({'invite_file': 'unused'}, registered=True)

    def test_retry_keys_and_local_references(self):
        self.assertEqual(cli_request.retry_key('revoke-invite', {'invite_id': FIRST}, ''), FIRST)
        with self.assertRaisesRegex(cli_request.InvalidRequest, 'full invite_id'):
            cli_request.retry_key('revoke-invite', {'invite_id': 'wrong'}, '')
        with self.assertRaisesRegex(cli_request.InvalidRequest, '1..96'):
            cli_request.retry_key('gift', {}, 'x' * 97)
        self.rejected('@CODE', 'resolve', FIRST)
        self.assertEqual(self.arguments('resolve', '@a', '@b')['object_ids'], ['@a', '@b'])


class Pages(Commands):
    def test_cursor_types_and_scoped_short_codes(self):
        self.assertEqual(self.arguments('search', '@a', '--before', '5'), dict(action='search', keyword='@a', before=5))
        options = self.arguments('discussion', '@a', '--before', '@b')
        with self.assertRaises(brief.UnknownReference):
            brief.expand_ids(options, {'@a': FIRST})
        self.assertEqual(brief.expand_ids(options, {'@a': FIRST, '@b': SECOND}),
                         dict(action='discussion', discussion_id=FIRST, before=SECOND))
        self.assertEqual(self.arguments('list', '--sort', 'reward', '--before', '90:4')['before'], '90:4')
        self.rejected('invalid int', 'history', '--before', '@a')

    def test_compact_cursor_is_the_last_visible_item(self):
        items = [dict(seq=n, reward_g=90, eligible=True, can_cancel=False) for n in range(9, 3, -1)]
        page = cli_output.summary('list', dict(items=items, sort='reward', next_before='90:4'))
        self.assertEqual(page, dict(sort='reward', items=[{'reward_g': 90}] * 5, next_before='90:5'))
        items = [dict(message_id=str(n), body='文' * 161) for n in range(6)]
        unread = cli_output.summary('unread', {'items': items})
        self.assertTrue(unread['more'])
        self.assertNotIn('next_before', unread)
        self.assertEqual(unread['items'][-1], dict(message_id='4', body_preview='文' * 160, body_chars=161, body_lines=1))


class Tasks(Commands):
    def test_only_id_arguments_expand_and_notes_stay_optional(self):
        options = self.arguments('post', '@a', '--criteria', '@b', '--reward', '30', '--deposit', '1', '--retry', 'once',
                                 '--exclude-member-id', '@a', '--exclude-member-id', SECOND, '--offline-plan', '@b')
        self.assertEqual(brief.reference_codes(options), {'@a'})
        self.assertEqual(options.pop('key'), 'once')
        action = options.pop('action')
        self.assertEqual(cli_request.payload(action, brief.expand_ids(options, {'@a': FIRST})),
                         dict(title='@a', criteria='@b', reward_g=30, deposit_g=1, excluded_member_ids=[FIRST, SECOND],
                              communication={'offline_plan': '@b'}))
        self.assertNotIn('communication', cli_request.payload('post', {}))
        self.assertEqual(self.arguments('take', FIRST), dict(action='take', task_id=FIRST, version=None, key=None))
        self.rejected('invalid int', 'take', FIRST, '--version', 'bad')

    def test_preview_omits_evidence_not_amounts_or_deadlines(self):
        reply = dict(terms={'dispute': dict(fee_g=5, appeal_seconds=60, note='text')},
                     submission={'body': 'text'}, dispute={'appeal_body': 'secret'}, reward_g=30, attempt_id=FIRST)
        self.assertEqual(cli_output.summary('show', reply),
                         dict(preview=True, terms={'dispute': dict(fee_g=5, appeal_seconds=60)},
                              submission={'body_omitted': True}, dispute={'appeal_body_omitted': True},
                              reward_g=30, attempt_id=FIRST))


class Output(unittest.TestCase):
    def test_scene_or_json_and_retry_hints(self):
        def scene(action, result, detail):
            return '详' if detail else None
        for view in ('scene', 'brief', 'full'):
            self.assertEqual(cli_output.output('me', {'id': '@a'}, view, scene), b'{"id":"@a"}\n')
        self.assertEqual(cli_output.output('me', {}, 'detail', scene), '详\n'.encode())
        for action, hint in [('send', 'retry same key/input'), ('me', 'retry me with the same arguments')]:
            error = cli_output.transport_error(action, 'tls', 'TimeoutError')
            self.assertEqual(error['hint'], 'check the guild hostname, certificate and trusted CAs; ' + hint)
