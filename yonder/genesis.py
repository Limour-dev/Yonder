"""Establish the physical epoch. Writer authority is not a resident credential."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import secrets
import sqlite3

from cryptography.hazmat.primitives.asymmetric import mldsa, mlkem

from . import identity, income, members, ownership, store
from .common import DAY_MS, encode, epoch_ms
from .kernel import Call
from .schema import create_schema
from .secret_files import invite_code, private_file
from .store import DAILY_G, DB_NAME, MAX_G, UNCLAIMED_CAP_G, birth, check_database, uid, utc_now


def starter_key(path):
    """A portable client file, never opened by the server or needed for restart."""
    key = mldsa.MLDSA65PrivateKey.generate()
    recipient = identity.b64(mlkem.MLKEM768PrivateKey.generate().private_bytes_raw())
    binding = key.sign(encode(['yonder:member:v1', recipient, {}]))
    doc = dict(format='yonder-member', version=1, extensions={}, binding=identity.b64(binding),
               identity=dict(algorithm='ML-DSA-65', private_key=identity.b64(key.private_bytes_raw())),
               encryption=dict(algorithm='ML-KEM-768', private_key=recipient))
    with private_file(path) as stream:
        stream.write(encode(doc).decode() + '\n')
    return key


class Opening(sqlite3.Connection):
    schema = 'main'


def _furnish(db, host, credential, key, code):
    guild = dict(db.execute('SELECT * FROM world').fetchone())
    now = guild['opened_at']

    def act(at, action, data, write):
        nonce, request = secrets.token_hex(32), secrets.token_hex(16)
        sig = key.sign(identity.message(nonce, action, data, request))
        public = identity.b64(key.public_key().public_bytes_raw())
        proof = f'{identity.PROOF_SCHEME} {nonce} {public} {identity.b64(sig)}'
        handle = identity.verify_request(proof, nonce, action, data, request)
        if not db.execute('SELECT 1 FROM credentials WHERE id=? AND member_id=? AND key_hash=? AND revoked_at IS NULL',
                          (credential, host, bytes.fromhex(handle))).fetchone():
            raise ValueError('invalid opening credential')
        call = Call(db, host, credential, False, guild, at, action, data, request)
        call.complete(uid(db), store.request_digest(data), write)

    # Whole days, claiming before the next day would overflow the reservoir.
    stride = max(1, guild['unclaimed_cap_g'] // guild['daily_g']) * DAY_MS
    at = guild['created_at']
    while at < now:
        at = min(at + stride, now)
        amount = income.status(db, host, at)['pending_g']
        act(at, 'claim-ubi', dict(amount_g=amount), income.mutate)
    from .inlets import install
    stream, entry = uid(db), guild['entry_s']
    db.executemany("INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,?,?,?,'{}')",
                   ((stream, 150, stream, now), (entry, 129, entry, now)))
    install(db, host, stream, dict(history_policy='public', sender_policy='resident', notification_policy='none', title='公会'))
    db.execute("INSERT INTO spaces VALUES (?,'大厅',1,?,?)", (entry, host, entry))
    db.execute('INSERT INTO stays VALUES (?,?,?,?,1,0,NULL)', (entry, host, entry, now))
    act(now, 'found-interior', dict(title='告示板'), _board)
    act(now, 'invite', dict(invite_hash=sha256(code.encode()).hexdigest()), members.mutate_authenticated)


def _board(call, space):
    db = call.db
    shell, key = uid(db), uid(db)
    entry = call.guild['entry_s']
    facts = dict(title=call.data['title'], object_id=shell, key_id=key, via_space_id=entry)
    for obj in (shell, key):
        birth(db, obj, 'O', space)
        store.transfer(db, space, 'create', obj, call.actor, store.USED, store.CREATE_G, actor=call.actor)
        db.execute('INSERT INTO custody(id,space_id,changed_event) VALUES (?,?,?)', (obj, entry, space))
    db.execute('INSERT INTO fastenings VALUES (?,?)', (shell, key))
    db.execute('INSERT INTO spaces VALUES (?,?,1,?,?)', (space, facts['title'], shell, shell))
    from .rights import issue
    issue(db, call.actor, space, entry, 'enter', space)
    issue(db, call.actor, space, space, 'display', space)
    return shell, facts


def initialize(directory: Path, *, clock=utc_now, history_days=None, daily_g=DAILY_G,
               unclaimed_cap_g=UNCLAIMED_CAP_G, host_key_hash=None):
    amounts = (daily_g, unclaimed_cap_g)
    if any(type(n) is not int or not 0 < n <= MAX_G for n in amounts):
        raise ValueError(f'income and cap must be integers between 1 and {MAX_G}')
    starter = host_key_hash is None
    if history_days is None:
        history_days = 10 if starter else 0
    if type(history_days) is not int or not 0 <= history_days <= 3660 or (not starter and history_days):
        raise ValueError('invalid history length for this layout')
    if not starter and len(bytes.fromhex(host_key_hash)) != 32:
        raise ValueError('expected host key fingerprint')
    directory.mkdir(mode=0o700)
    if starter:
        key = starter_key(directory / 'host.key')
        host_key_hash = identity.fingerprint(key.public_key())
    path = directory / DB_NAME
    private_file(path).close()
    with closing(sqlite3.connect(path, isolation_level=None, factory=Opening)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA foreign_keys=ON')
        create_schema(db)
        now = epoch_ms(clock())
        node, guild = secrets.randbelow(2**63 - 1) + 1, secrets.randbelow(2**63 - 1) + 1
        db.row_factory = sqlite3.Row
        store.install_arithmetic(db)
        start = now - history_days * DAY_MS
        if start <= 0:
            raise ValueError('world epoch must be positive')
        # Addresses in this layout, not special identities in the kernel.
        home, entry = 1, 4 if starter else None
        reserved = entry or home
        db.execute('INSERT INTO world VALUES (1,?,?,?,?,?,?,0,?,?,?,?,?,?)',
                   (node, guild, reserved + 1, home, entry, reserved, store.INCOME_POLICY,
                    store.CONTRACT_RULES, now, *amounts, start))
        host, credential = store.register(db, bytes.fromhex(host_key_hash), start)
        birth(db, home, 'S', host)
        db.execute("INSERT INTO spaces VALUES (?,'',1,?,?)", (home, host, host))
        # The host is present in its own interior but does not physically contain itself.
        db.execute('INSERT INTO stays VALUES (?,?,?,?,1,0,NULL)', (home, host, host, start))
        if starter:
            code = invite_code()
            _furnish(db, host, credential, key, code)
            with private_file(directory / 'root.invite') as stream:
                stream.write(code + '\n')
        check_database(db)
        db.commit()
    ownership.initialize(directory, f'{node:016x}', f'{guild:016x}')
