# Yonder server

Run one Yonder guild on Linux with Python 3.13+ and a local filesystem. The wheel contains the API server, not the Web, Skill or Bridge clients.

## Guild compatibility

Schema 135 keeps each change to a description. Only the current edition is guild-visible; past editions and withdrawals are private to their respective authors. Keep older nodes on matching code. Never edit version numbers, reinitialize an existing directory or serve a copy as a second writer.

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

Neither joining first nor holding the seal confers a guild office. New guilds have no administrator, moderator or appeals officer, so reports can be recorded but not adjudicated and duties cannot be assigned.

To restart, use `serve` with the same directory, not `init`. Run `yonder-server serve --help` for timer recovery options.

## Build the wheel

From the repository root:

```sh
python3 -m pip wheel --no-deps --wheel-dir dist .
```

Share the resulting `dist/yonder_server-*.whl`. The build skips downloading runtime dependencies; pip resolves them when the recipient installs the wheel. To install directly from a checkout instead, run `python3 -m pip install .` at the repository root.

To publish, push a `vX.Y.Z` tag matching the version in `pyproject.toml`. GitHub Actions builds the wheel from that tag, checks it in a fresh environment and attaches it to a GitHub Release with a hash-verified pip command.
