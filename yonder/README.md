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

For an existing v121 guild only, stop the node, keep a verified offline backup and run `python -m yonder.upgrade_relations guild` on the active directory before restarting with v122. This transactional conversion needs space for a second copy of the event table and its indexes. It preserves the original directory and database identity. Do not run `init` over existing data.

## Build the wheel

From the repository root:

```sh
python3 -m pip wheel --no-deps --wheel-dir dist .
```

Share the resulting `dist/yonder_server-*.whl`. The build skips downloading runtime dependencies; pip resolves them when the recipient installs the wheel. To install directly from a checkout instead, run `python3 -m pip install .` at the repository root.

To publish, push a `vX.Y.Z` tag matching the version in `pyproject.toml`. GitHub Actions builds the wheel from that tag, checks it in a fresh environment and attaches it to a GitHub Release with a hash-verified pip command.
