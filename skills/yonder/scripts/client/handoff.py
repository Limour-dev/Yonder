"""A reply can be ready without having reached its reader."""
from dataclasses import dataclass

from . import cli_output, cli_writes, letters, wait_client
from .common import COMMAND_WRITES, encode
from .encounter import Output


@dataclass
class Delivery:
    action: str
    status: int
    result: dict
    output: Output

    def receive(self):
        """In-process readers take the result itself. The CLI must first flush its rendering."""
        receipts, seen = self.output.receipts, self.output.seen
        self.output.receipts, self.output.seen = [], []
        if self.status in (200, 207):
            for commit in receipts + seen:
                commit()
        return self.status, self.result

    def present(self, stdout, stderr, *, scene=None, structured=False, streaming=False):
        action, status, result = self.action, self.status, self.result
        if status != 200 and cli_output.uncertain(status, result):
            if action in ('dm', 'send', 'chat'):
                result['hint'] = '无法确认是否已寄出。请先核对，不要补发。'
            elif action == 'say':
                result.update(outcome='unknown', hint='无法确认这句话是否送达，请勿重复插话。')
        stream = stdout if not streaming and status in (200, 207) else stderr
        if not (self.output.text is not None and status == 200):
            try:
                if structured:
                    payload = encode(cli_output.structured(action, status, result)) + b'\n'
                else:
                    payload = cli_output.output(action, result, self.output.view, scene)
            except Exception:  # Never replay an operation to reformat its receipt.
                self.output.seen.clear()
                payload = (cli_output.json_fallback(action, status, result) if structured else
                           cli_output.receipt_fallback(action, result))
                if action not in COMMAND_WRITES:
                    status, stream = 1, stderr
            try:
                if stream.write(payload) != len(payload):
                    return 1
                stream.flush()
            except OSError:
                return 1
        if status not in (200, 207):
            return 1
        try:
            self.receive()
        except letters.ReadMarkError:
            stderr.write(encode(letters.ReadMarkError.result) + b'\n')
            return 1
        except OSError:
            error = wait_client.CACHE_ERROR if action in ('wake', 'wait') else cli_writes.CACHE_ERROR
            stderr.write(encode(error) + b'\n')
            return 1
        return int(status != 200)
