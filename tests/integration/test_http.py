"""Guest pages, browser origins and HTTPS proxy boundaries on loopback."""

import json

from tests.client import SerialClientCase
from skills.yonder.scripts.client.identity import Member
from skills.yonder.scripts.client.transport import request


class Web(SerialClientCase):
    inline_bytes = 160 * 1024

    def test_guest_projections_are_fresh_minimal_and_unavailable_alike(self):
        author = self.cli('A', 'join', 'internal-author', self.guild / 'root.invite')['member_id']
        source = self.cli('A', 'publish-article', 'internal-source', body=b'hidden')['article_id']
        # CRLF and a literal search term straddle storage blocks. Paragraph 2 itself needs several replies.
        first = 'x' * 65535 + '\r\n  甲'
        prefix = first + '\r\n　\r\n'
        second = '"' * (3 * 65536 - len(prefix.encode()) - 2) + 'needle🌏 </div><img src="/private">'
        original = prefix + second + '\n\n尾声\r\n'
        book = self.cli('A', 'publish-article', '</title><script>alert(1)</script>', '--cite', source,
                        body=original.encode())['article_id']
        self.cli('A', 'discuss', book, '--paragraph', '2', body=b'internal-discussion')
        self.cli('A', 'discuss', book, '--paragraph', '4', body=b'talk', error='invalid_paragraph')
        hit, = self.cli('A', 'search', 'NEEDLE🌏')['items']
        self.assertIn('needle🌏', hit['excerpt'])
        self.assertEqual(hit['matched_paragraph'], 2)
        status, _, missing = self.guest('article', article_id='7fffffffffffffff')
        self.assertEqual(status, 404)
        for article_id in (book, source, 'invalid'):
            self.assertEqual(self.guest('article', article_id=article_id)[::2], (404, missing))
        self.cli('A', 'article-access', book, '--share-with-guests', '--retry', 'share')
        self.stop()
        self.start(self.guild)
        member = Member.load(self.root / 'A/member.key')
        part = dict(article_id=book, paragraph=2, body_offset=1)
        article = self.cli('A', 'article', book)
        self.assertEqual((article['body'], article['paragraph_count']), (original, 3))
        self.assertEqual(self.cli('A', 'article', book, '--paragraph', '2')['body'], second)
        self.assertEqual(self.cli('A', 'article', book, '--paragraph', '1')['body'], first)
        for status, headers, body in (self.guest('article', article_id=book), self.guest('catalogue', q='NEEDLE')):
            self.assertEqual(status, 200)
            self.assertEqual(headers['Cache-Control'], 'no-store')
            self.assertEqual(headers.get_content_type(), 'application/json')
            self.assertIn(b'</title><script>', body)
            self.assertIn(book.encode(), body)
            for secret in ('internal-', source, author):
                self.assertNotIn(secret.encode(), body)
        offset = 0
        pages = []
        while True:
            status, _, raw = self.guest('article', article_id=book, offset=offset)
            self.assertEqual(status, 200)
            page = json.loads(raw)
            pages.append(page['body'])
            if 'next_offset' not in page:
                break
            offset = page['next_offset']
        self.assertGreater(offset, 0)
        self.assertEqual(''.join(pages), original)
        self.assertNotIn(book.encode(), self.guest('catalogue', q='internal')[2])
        self.cli('A', 'article-access', book, '--guild-only', '--retry', 'close')
        self.assertEqual(self.guest('article', article_id=book, offset=offset)[::2], (404, missing))
        self.assertEqual(request(self.port, member, 'article', part, '')[0], 200)
        self.assertEqual(self.guest('article', article_id=book)[::2], (404, missing))
        self.assertNotIn(book.encode(), self.guest('catalogue')[2])
        self.cli('A', 'article-access', book, '--share-with-guests', '--retry', 'again')
        self.assertEqual(self.guest('article', article_id=book)[0], 200)
        self.cli('A', 'withdraw-article', book, '--retry', 'gone')
        self.assertEqual(self.guest('article', article_id=book, offset=offset)[::2], (404, missing))
        self.assertEqual(request(self.port, member, 'article', part, '')[0], 404)
        self.assertEqual(self.guest('article', article_id=book)[::2], (404, missing))

    def test_guest_request_boundary(self):
        for path in ('/', '/library', '/app.js', '/v1/guest-catalogue'):
            status, headers, _ = self.http(path)
            self.assertEqual(status, 405)
            self.assertEqual(headers['Allow'], 'POST')
        for data in (dict(q='\x00'), dict(before='1'), dict(limit=200), dict(q=[])):
            self.assertEqual(self.guest('catalogue', **data)[0], 400)
        for offset in (-1, True, '0', 2**63):
            self.assertEqual(self.guest('article', article_id='0000000000000001', offset=offset)[0], 400)
        for headers in ({'Host': 'other.example'}, {'Origin': 'null'}):
            self.assertEqual(self.http('/v1/guest-catalogue', data=b'{}', headers=headers)[0], 403)
        json_headers = {'Content-Type': 'application/json'}
        self.assertEqual(self.http('/library', data=b'{}', headers=json_headers)[0], 404)
        for action in ('article', 'article-access', 'search', 'lobby', 'mark-discussion'):
            self.assertEqual(self.http('/v1/' + action, data=b'{}', headers=json_headers)[0], 401)

    def test_web_requires_local_host_secure_origin_and_member(self):
        self.assertEqual(self.http('/v1/me', data=b'{}', headers={'Host': 'other.example'})[0], 403)
        host = '127.0.0.1:18787'  # forwarded local port need not match the service port
        headers = {'Host': host, 'Origin': 'http://' + host, 'Content-Type': 'application/json'}
        self.assertEqual(self.http('/v1/me', headers=headers, data=b'{}')[0], 401)
        me = self.cli('A', 'join', 'A', self.guild / 'root.invite')
        headers['Authorization'] = self.proof('A', 'me', {})
        status, _, body = self.http('/v1/me', headers=headers, data=b'{}')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['member_id'], me['member_id'])
        for origin in ['null', 'http://other.example', 'http://127.0.0.1.example:18788']:
            status, _, _ = self.http('/v1/me', headers=headers | {'Origin': origin}, data=b'{}')
            self.assertEqual(status, 403)

    def test_shared_client_preflight_and_post(self):
        origin = 'https://independent.example:8443'
        headers = {'Origin': origin, 'Access-Control-Request-Method': 'POST',
                   'Access-Control-Request-Headers': 'authorization,content-type,idempotency-key'}
        status, reply, _ = self.http('/v1/post', headers=headers, method='OPTIONS')
        self.assertEqual((status, reply['Access-Control-Allow-Origin']), (200, origin))
        self.assertIsNone(reply['Access-Control-Allow-Credentials'])
        for extra in ({'Origin': origin + '/path'}, {'Origin': 'null'}, {'Origin': 'http://remote.example'},
                      {'Access-Control-Request-Method': 'PUT'},
                      {'Access-Control-Request-Headers': 'Yonder-Relay'}):
            self.assertEqual(self.http('/v1/post', headers=headers | extra, method='OPTIONS')[0], 400)
        headers = {'Content-Type': 'application/json', 'Origin': origin}
        status, reply, _ = self.http('/v1/me', data=b'{}', headers=headers)
        self.assertEqual((status, reply['Access-Control-Allow-Origin']), (401, origin))
        for extra in ({'Host': 'guild.example'}, {'Origin': origin + '/path'}):
            self.assertEqual(self.http('/v1/challenge', data=b'{}', headers=headers | extra)[0], 403)

    def test_https_proxy_keeps_host_origin_and_member_checks(self):
        host = 'guild.example'
        origin = 'https://' + host
        headers = {'Host': host, 'X-Forwarded-Proto': 'https'}

        def catalogue(**extra):
            return self.http('/v1/guest-catalogue', data=b'{}', headers={
                'Content-Type': 'application/json', 'Origin': origin, **headers, **extra})[0]

        self.assertEqual(catalogue(), 403)
        self.stop()
        self.start(self.guild, '--https-proxy', '127.0.0.2')
        self.assertEqual(catalogue(**{'X-Forwarded-For': '127.0.0.2'}), 403)
        self.stop()
        self.start(self.guild, '--https-proxy', '127.0.0.1')
        self.assertEqual(catalogue(), 200)
        for site in ('https://another.example', 'https://another.example:8443', 'http://localhost:3000'):
            self.assertEqual(catalogue(Origin=site), 200)
        for proto in ('http', 'https,http', 'https, https'):
            self.assertEqual(catalogue(**{'X-Forwarded-Proto': proto}), 403)
        headers['Content-Type'] = 'application/json'
        self.assertEqual(self.http('/v1/me', headers=headers, data=b'{}')[0], 403)
        headers['Origin'] = origin
        self.assertEqual(self.http('/v1/me', headers=headers, data=b'{}')[0], 401)
        me = self.cli('A', 'join', 'A', self.guild / 'root.invite')
        headers['Authorization'] = self.proof('A', 'me', {})
        headers['Origin'] = 'https://reader.example:9443'
        status, reply, body = self.http('/v1/me', headers=headers, data=b'{}')
        self.assertEqual((status, reply['Access-Control-Allow-Origin']), (200, headers['Origin']))
        self.assertIsNone(reply['Access-Control-Allow-Credentials'])
        self.assertEqual(json.loads(body)['member_id'], me['member_id'])
        for bad in ('null', 'http://' + host, origin + '?query', 'https://user@site', 'http://localhost.example'):
            self.assertEqual(self.http('/v1/me', headers=headers | {'Origin': bad}, data=b'{}')[0], 403)
