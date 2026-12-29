"""Per-process admission limits, owned by the server's event loop."""
from collections import OrderedDict
from ipaddress import ip_address
import os
from pathlib import Path
from time import monotonic

from .store import Problem


def memory_budget():
    # Reserve at least half the available memory for the interpreter, SQLite,
    # replies and the OS. A container may see a much larger host via sysconf.
    free = os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
    try:
        root = Path('/sys/fs/cgroup')
        limit = int((root / 'memory.max').read_text())
        free = min(free, limit - int((root / 'memory.current').read_text()))
    except (OSError, ValueError):
        pass
    return max(0, free // 2)


def connection_budget(available):
    # Leave descriptors for SQLite, temporary files, logs and the listener.
    # An ASGI connection may retain a transport buffer and several TLS frames.
    import resource
    files, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
    # Bound per-loop work even on a large host: all clients share a single writer.
    return max(8, min(512, files // 2, available // (512 << 10)))

def client_address(peer, headers, trusted_proxy):
    # Only use a single address overwritten by the configured TLS terminator.
    # Missing or ambiguous forwarding shares the proxy's own budget.
    if trusted_proxy and headers.getlist('X-Forwarded-Proto') == ['https']:
        try:
            [value] = headers.getlist('X-Forwarded-For')
            if '%' not in value and len(value) <= 45:
                address = ip_address(value)
                return str(getattr(address, 'ipv4_mapped', None) or address)
        except ValueError:
            pass
    return peer


class Buckets:
    """Charge attempts or bytes. Never evict a live counter to admit a new key."""
    def __init__(self, burst, per_second, capacity=4096):
        self.burst = burst
        self.rate = per_second
        self.capacity = capacity
        self.entries = OrderedDict()

    def allow(self, key, cost=1):
        now = monotonic()
        # All buckets are full after the same idle interval, in last-use order.
        while self.entries:
            oldest = next(iter(self.entries.values()))
            if now - oldest[0] < self.burst / self.rate:
                break
            self.entries.popitem(last=False)
        if len(self.entries) >= self.capacity and key not in self.entries:
            return False
        last, tokens = self.entries.pop(key, (now, self.burst))
        tokens = min(self.burst, tokens + (now - last) * self.rate)
        allowed = tokens >= cost
        self.entries[key] = now, tokens - cost if allowed else tokens
        return allowed

    def require(self, key):
        if not self.allow(key):
            raise Problem('rate_limited', 'retry later', 429)
