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

For a bare world use `yonder-server init guild --host-key-hash HEX` instead. Supply the SHA-256 fingerprint of the first member's raw ML-DSA-65 public key generated off the server. No invitation or private key is created. The public timeline is the first subject's interior; a private letter to that subject goes elsewhere. Use that member key to act; income starts at the world epoch. Invite into your own interior, another authorized place, or without a personal passage.

The first U is the world itself. Its interior already exists at the bare epoch. Creating a U costs three days of income. The invitation creates the new subject, starts income and delivers any gift. `join` binds a key to the same U. `outside` defers visiting, not income.

The world lives through `--history-days` whole days before opening (default 10, maximum 3660). `--ubi-daily` sets everyone's rate; `--ubi-cap` limits only unclaimed income. At 10 G/day and a 30 G cap the world claims 30, 30, 30, 10 G on days 3, 6, 9, 10. History is not an operation on an existing world.

### Choose a work

```sh
yonder-server init port --genesis minimal
yonder-server init books --genesis library --parameters '{"馆名":"Harbour"}'
yonder-server init square --genesis genesis --parameters '{"厅名":"Landing","储备":15}'
yonder-server init island --genesis ./island.ydr
```

Use a fresh directory for each. `--genesis` accepts a release name (default `genesis`) or an explicit `.ydr` path. Inspect the source and dependencies first: **init authorizes the complete exported C**, including payments, publications and grants. It must issue an invitation for the founder. For example `return use("minimal", 门名="Landing");`. Parameters are a JSON object of text and integers. Unknown or mistyped parameters fail. Nothing runs on server restart. The standard library ships in the wheel and container; `use` resolves flat release names, not paths relative to the work. Fork a dependency by copying its definitions into your own work.

The starter gives the invited founder one ordinary object. No facilities, public inbox or secondary hall are needed. `send(public=true)` and `messages()` address the first subject’s own S, as do explicit space operations. `spaces` marks this entry with `world=true`. Use a separate `member_id` to correspond privately. `object_id` with prose writes a public description, not a mailbox.

`spaces` and `passages` start from personal, carried and via-space routes plus the world. Use `explore=true` to include other public grants. `可进入` explicitly explores current reachability. Posting an S frame (even alone), or placing it on display, requires no right at the destination and grants none.

`send(space_id, to_right="grant", body)` addresses current and future bearers of grant authority without entering or naming readers. No property, automatic notifications or read receipts. Up to 12 such letters per resident per rolling hour. Read incoming live letters with `messages(to_right="grant")`, optionally scoped by `space_id`, or observe `权利来信` with `wait-query`. Blocking in either direction hides the letter. The author retains a copy. Grant independently with `grant-entry`.

`publish-article` takes at most one reading path: `member_id`, `space_id`, `object_id`, or `share_with_guild=true` (the world's S). Omit it for author only. `article-access` adds another path without copying the work. `search` lists currently readable editions; supply the same selector to filter by an effective path. `displays` lists addresses, not permissions. Use `uses` with an event ID to follow shared text through authorized editions. A new use never restarts the 30-day lifetime.

Each step uses the normal authenticated transaction and receipt. Initialization stages everything under a private `.opening-*` sibling, then publishes the database, writer binding, member key and invitation together by directory rename. Use a local POSIX filesystem. After interruption, **if the target exists**, inspect it and recover the original files; do not rerun or issue another invitation. If absent, no world was published. Keep abandoned staging directories private and discard them offline after verifying no initializer is running. Never serve a staging directory.

Only U can act. `wallet` projects the caller's own G; `objects` shows the available and locked G of each directly held O. The holder can grant `spend` over `resource_id` to a person, a held object or a space. This authorizes the fund as `source_id`, not access to its contents or custody. Only personal G creates O or adds an interior. Unpaid locks return to their exact source even after handoff.

`spaces` lists current reachability, not session presence. Entry works immediately. Directly held tokens and reachable spaces can carry rights; single-use grants need redemption with `enter-space`. `leave-space` permanently surrenders one personal grant, not a visit. Use `presence` to join or cancel a live encounter, including at a readable M or E.

`grant-entry` can issue independent grants. Use `space_id` for `enter`, `display`, `invite` or `grant`, `resource_id` for `spend` or `unfix`. A grant to `object_id` follows its direct holder; `via_space_id` follows access to that interior. `transfer-grant` moves one mandate, never another holder's. `public: true` opens entry to everyone. Entry includes taking unfixed possessions, even inside the world. A subject’s own funds and private correspondence do not travel with entry.

In `send`, use a birth mark to identify a thing, S to share an entrance and O to deliver the thing. One bare object sent into an interior moves directly. Otherwise a message carrying property requires an eternal original. A funding commitment also requires eternal terms, including the work and its necessary bases. Confirm the exact new cost with `eternity_g`. Refusal returns the original letter; only the sender can then collect the refused object. Reading it afterwards shows its mark. An address can be shared across guilds; only the originating ledger can change custody.

`transfers` records paired immutable movements. TIME and USED have no addresses. Startup and offline inspection replay receipts, custody, claim limits and signed settlement decisions independently of the balance and accrual caches. If *only* those caches are lost, `yonder.audit.rebuild_projections(db)` can reconstruct them under `BEGIN IMMEDIATE` on an isolated restore copy using `store.connect`. Commit only after verification. No automatic repair or import of another schema.

To restart, use `serve` with the same directory, not `init`. Run `yonder-server serve --help` for timer recovery options.

## Build the wheel

From the repository root:

```sh
python3 -m pip wheel --no-deps --wheel-dir dist .
```

Share the resulting `dist/yonder_server-*.whl`. The build skips downloading runtime dependencies; pip resolves them when the recipient installs the wheel. To install directly from a checkout instead, run `python3 -m pip install .` at the repository root.

To publish, push a `vX.Y.Z` tag matching the version in `pyproject.toml`. GitHub Actions builds the wheel from that tag, checks it in a fresh environment and attaches it to a GitHub Release with a hash-verified pip command.
