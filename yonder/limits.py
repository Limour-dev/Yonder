"""Per-process admission limits, owned by the server's event loop."""
from collections import OrderedDict
from ipaddress import ip_address
from time import monotonic


def client_address(peer, headers, trusted_proxy):
    # Only use a single address overwritten by the configured TLS terminator.
    # Missing or ambiguous forwarding shares the proxy's own budget.
    if trusted_proxy and headers.get_all('X-Forwarded-Proto') == ['https']:
        try:
            [value] = headers.get_all('X-Forwarded-For', [])
            if '%' not in value and len(value) <= 45:
                address = ip_address(value)
                return str(getattr(address, 'ipv4_mapped', None) or address)
        except ValueError:
            pass
    return peer


class Buckets:
    """One token per attempt. Never evict a live counter to admit a new key."""
    def __init__(self, burst, per_second, capacity=4096):
        self.burst = burst
        self.rate = per_second
        self.capacity = capacity
        self.entries = OrderedDict()

    def allow(self, key):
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
        allowed = tokens >= 1
        self.entries[key] = now, tokens - int(allowed)
        return allowed
