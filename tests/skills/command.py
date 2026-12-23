"""The bundled Skill's parser and renderer are not part of the plain CLI."""
from tests.client import SerialClientCase


class SkillCase(SerialClientCase):
    def skill_command(self, *args, body=b''):
        from skills.yonder.scripts.guide import GuildParser
        from skills.yonder.scripts.scene import render
        return self.client_command(*args, body=body, parser_class=GuildParser, scene=render)
