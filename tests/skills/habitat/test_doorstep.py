"""Installed homes handle correspondence and consent before guild membership."""
import re
import subprocess
from pathlib import Path

from tests.client import SerialClientCase


class Doorstep(SerialClientCase):
    def setUp(self):
        super().setUp()
        self.home = self.root / '.habitat' / 'Alice'
        self.yonder = self.home / 'bin/yonder'
        self.habitat = Path('skills/habitat/habitat').absolute()
        self.run_cli(self.habitat, 'settle', 'Alice')
        self.run_cli('skills/yonder/yonder', 'install', self.home)
        self.cli('A', 'join', 'Lin', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')

    def run_cli(self, *argv, text=''):
        result = subprocess.run(argv, capture_output=True, input=text, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return result.stdout

    def decide(self, x, label):
        choices = self.run_cli(self.yonder, x, '?')
        command = re.search(label + r'.*?(⟬C[0-9]+⟭)', choices)[1]
        self.assertIn('尚未实施', self.run_cli(self.yonder, command))
        return self.run_cli(self.yonder, command, '!')

    def test_only_correspondence(self):
        article = self.cli('A', 'publish-article', 'Map', body=b'River bends')['article_id']
        self.cli('A', 'article-access', article, '--share-with-guests')
        ref = self.cli('A', '--brief', 'article', article)['article_id']
        path = self.root / 'contact'
        self.cli('A', 'invite', path, '--contact', body=f'Look at {ref}'.encode())
        x = self.run_cli(self.habitat, 'deliver', 'Alice', path).split()[-1]
        choices = self.run_cli(self.yonder, x, '?')
        self.assertNotIn('加入公会，', choices)
        text = self.run_cli(self.yonder, x)
        paper = re.search('⟬D[0-9]+⟭', text)[0]
        self.assertIn('River bends', self.run_cli(self.yonder, paper))
        self.assertFalse((self.home / 'yonder/guilds').exists())
        self.assertIn('没有加入', self.decide(x, '建立私人往来'))
        self.run_cli(self.yonder, 'send', re.search('⟬U[0-9]+⟭', text)[0], text=f'About {paper}')
