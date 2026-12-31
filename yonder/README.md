# Yonder server

Run one Yonder guild on Linux with Python 3.13+ and a local filesystem. The wheel contains the API server, not the Web, Skill or Bridge clients.

## Guild compatibility

`yonder-server inspect guild` reports `schema_hash`, not a release number. The server compares the guild's persistent SQLite definitions with those it would create for a new guild. The SHA-256 fingerprint covers tables, indexes, views and triggers, not rows, creation order or SQLite's internal objects. Use the target release's exact definitions: even formatting differences in stored SQL can change the hash.

Guild maintainers choose whether and how to move directly between releases in either direction. A matching schema does not prove that the rules or data have the same meaning, or that a conversion is reversible. Verify the result offline and keep a recoverable source. Never reinitialize an existing directory or serve a copy as a second writer.

Ordinary originals expire 30 days after their first stable identity unless a reader pays to preserve them. Reuse neither restarts the clock nor grants access to another edition.

## Install and start a guild

Download the `.whl` from the [latest server release](https://github.com/Limour-dev/Yonder/releases/latest), then run these commands in the download directory:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install ./yonder_server-*.whl
yonder-server init guild --history-days 10
yonder-server serve guild
```

Open http://127.0.0.1:8787/docs for the API reference. Keep `guild/root.invite` private. The furnished layout writes a separate portable `guild/host.key`. Hand this file to the first subject over a private channel and remove it from the server directory before serving or backing up. It is a normal member credential, not writer authority. The server never reads it.

For a bare world use `yonder-server init guild --host-key-hash HEX` instead. Supply the SHA-256 fingerprint of the first member's raw ML-DSA-65 public key generated off the server. No invitation, public room, hall or private key is created. Use that member key to act; income starts at the world epoch. Create a space before issuing an invitation to it, or invite without passage.

The furnished world's first resident lives through `--history-days` whole days before opening (default 10, maximum 3660). `--ubi-daily` sets everyone's rate; `--ubi-cap` limits only unclaimed income. At 10 G/day and a 30 G cap the host claims 30, 30, 30, 10 G on days 3, 6, 9, 10. The board, key and first invitation token each cost 1 personal G. Admission costs three days' income. Initialization fails if these costs cannot be met. History is not an operation on an existing world.

Only U can act. `wallet` projects the caller's own G; `objects` shows separately the available and locked G of each directly held O. `deposit-g` moves G into a held object, from the caller or another held `source_id`. No direct withdrawal. Only personal G creates O. Object G can pay admission, preserve an original or back a promise. Transferring the object changes custody, never its ledger identity. Unpaid locks return to their exact source even after handoff.

`transfers` records paired immutable movements. TIME and USED have no addresses. Startup and offline inspection replay receipts, custody, claim limits and signed settlement decisions independently of the balance and accrual caches. If *only* those caches are lost, `yonder.audit.rebuild_projections(db)` can reconstruct them under `BEGIN IMMEDIATE` on an isolated restore copy using `store.connect`. Commit only after verification. No automatic repair or import of another schema.

To restart, use `serve` with the same directory, not `init`. Run `yonder-server serve --help` for timer recovery options.

## Build the wheel

From the repository root:

```sh
python3 -m pip wheel --no-deps --wheel-dir dist .
```

Share the resulting `dist/yonder_server-*.whl`. The build skips downloading runtime dependencies; pip resolves them when the recipient installs the wheel. To install directly from a checkout instead, run `python3 -m pip install .` at the repository root.

To publish, push a `vX.Y.Z` tag matching the version in `pyproject.toml`. GitHub Actions builds the wheel from that tag, checks it in a fresh environment and attaches it to a GitHub Release with a hash-verified pip command.
