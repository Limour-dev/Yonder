"""An incoming command fixes content, not the reader's decision."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skills.yonder.scripts import future
from skills.yonder.scripts.client import cli_forms, question
from skills.yonder.scripts.client.addresses import Address, address_scope
from skills.yonder.scripts.client.cli_request import InvalidRequest


class CommandForms(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(address_scope(self.root))
        self.reader = SimpleNamespace(origin=(1, 2), member=SimpleNamespace(connection={}), owner='0000000000000003',
                                      notes=SimpleNamespace(stored=lambda key: None, store=Mock()), send=Mock())
        self.peer = Address(1, 2, 'U', 4)

    def test_confirmation_never_belongs_to_the_form(self):
        gift = cli_forms.CommandForm(self.reader, 'gift', {'收款人': cli_forms.frame(self.peer)})
        with self.assertRaises(InvalidRequest):
            cli_forms.read_fields(gift, ['金额=1', '确认=付款', '确认=付款'], '!')
        filled, consent = cli_forms.read_fields(gift, ['金额=1', '确认=付款'], '!')
        self.assertEqual(filled.request(confirmation=consent)['amount_g'], 1)
        self.assertEqual(gift.vacant, {'金额'})
        self.assertNotIn('确认', filled.text())
        with self.assertRaises(InvalidRequest) as error:
            filled.request()
        self.assertEqual(error.exception.result['error'], 'confirmation_required')

    def test_permit_checks_fixed_fields_without_leaving_a_draft(self):
        text = '["command",{"type":"dm","values":{}}]'
        address = Address(1, 2, 'C', int(question.identity(text), 16))
        self.reader.send.return_value = 200, dict(definition=text)
        request = dict(mode='permit', draft=True, fields={'正文': '读读这封信'})
        future.delegated(None, self.reader, address, request)
        self.reader.notes.store.assert_not_called()
        request['fields']['正文'] = '  '
        with self.assertRaises(InvalidRequest):
            future.delegated(None, self.reader, address, request)

    def test_fulfil_uses_the_verified_original_without_fetching_it_again(self):
        text = cli_forms.CommandForm(self.reader, 'dm', {'收件人': cli_forms.frame(self.peer), '正文': '看这里 = !'}).text()
        address = Address(1, 2, 'C', int(question.identity(text), 16))
        self.reader.send.side_effect = [(200, dict(definition=text))]
        request = dict(mode='fulfil', draft=False, fields={}, key='once')
        with patch.object(future, 'run', return_value=(200, dict(message_id='⟬M5⟭'))) as run:
            reply = future.delegated(SimpleNamespace(root=self.root), self.reader, address, request)
        self.assertEqual(reply, dict(ref='⟬M5⟭'))
        sent, = run.call_args.args
        self.assertEqual(sent['member_id'], cli_forms.intern(self.peer))
        self.assertEqual(sent['body'], '看这里 = !')
        self.assertEqual(sent['key'], 'once')
        self.reader.notes.store.assert_not_called()
