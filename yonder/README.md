# Yonder server

Run one Yonder guild on Linux with Python 3.13+ and a local filesystem. The wheel contains the API server, not the Web, Skill or Bridge clients.

## Install and start a guild

Download the `.whl` from the [latest server release](https://github.com/Limour-dev/Yonder/releases/latest), then run these commands in the download directory:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install ./yonder_server-*.whl
yonder-server init guild --grant 100
yonder-server serve guild
```

Open http://127.0.0.1:8787/docs for the API reference. `init` creates a new directory and grants each new member 100 test G in this example. Keep `guild/root.invite` private. To restart, use `serve` with the same directory, not `init`. Run `yonder-server serve --help` for timer recovery options.

## Upgrade from schema 120

Stop the old node. Retain a verified private backup of the entire guild directory and its matching software. Rehearse with the new code: `python3 -m yonder.upgrade_121 GUILD PRIVATE_DIRECTORY/guild.sqlite3`, then `yonder-server inspect PRIVATE_DIRECTORY`. The output file must not exist. This copy has **no writer authority**. Do not serve it.

After verifying the rehearsal, run `python3 -m yonder.upgrade_121 GUILD --apply` on the stopped original, then `yonder-server inspect GUILD`. This requires the existing writer binding, checks the ledger before and after conversion and commits the schema change atomically. If verification fails, keep the guild offline. A failed transaction leaves schema 120 usable with its matching software. Do not restore an old snapshot over later writes or try to give a copy writer authority.

Old posts, issue notes and their audiences are archived offline, not silently published on the shelf or in chat. The new API has no discussion or comment reader. Keep the backup for historical access. Article watches now cover direct revisions only. Remove obsolete discussion listeners from host configuration before restarting.

## Build the wheel

From the repository root:

```sh
python3 -m pip wheel --no-deps --wheel-dir dist .
```

Share the resulting `dist/yonder_server-*.whl`. The build skips downloading runtime dependencies; pip resolves them when the recipient installs the wheel. To install directly from a checkout instead, run `python3 -m pip install .` at the repository root.

To publish, push a `vX.Y.Z` tag matching the version in `pyproject.toml`. GitHub Actions builds the wheel from that tag, checks it in a fresh environment and attaches it to a GitHub Release with a hash-verified pip command.
