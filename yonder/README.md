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
yonder-server init guild --public-fund 100
yonder-server serve guild
```

Open http://127.0.0.1:8787/docs for the API reference. Keep `guild/root.invite` private.

By default the hall contains a 100 G public fund seal. **Anyone in the hall can take it until fixed or moved.** Use `--public-fund 0` for no seed. New members start at zero; `--ubi-daily` sets accrual and `--ubi-cap` limits only unclaimed income.

To restart, use `serve` with the same directory, not `init`. Run `yonder-server serve --help` for timer recovery options.

## Build the wheel

From the repository root:

```sh
python3 -m pip wheel --no-deps --wheel-dir dist .
```

Share the resulting `dist/yonder_server-*.whl`. The build skips downloading runtime dependencies; pip resolves them when the recipient installs the wheel. To install directly from a checkout instead, run `python3 -m pip install .` at the repository root.

To publish, push a `vX.Y.Z` tag matching the version in `pyproject.toml`. GitHub Actions builds the wheel from that tag, checks it in a fresh environment and attaches it to a GitHub Release with a hash-verified pip command.
