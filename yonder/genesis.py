"""Establish the physical epoch. Writer authority is not a resident credential."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import secrets
import sqlite3

from cryptography.hazmat.primitives.asymmetric import mldsa, mlkem

from . import identity, ownership, store
from .common import encode, epoch_ms
from .schema import create_schema
from .secret_files import create_invite, private_file
from .store import (CONSUMED, DAILY_G, DB_NAME, ISSUANCE, MAX_G, PUBLIC_FUND, UNCLAIMED_CAP_G,
                    birth, check_database, transfer, uid, utc_now)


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


def first_invitation(db, now, host, credential, key, code):
    # One finite opening endowment in the furnished layout. No standing
    # exemption from admission costs and no unsigned resident actions.
    obj, letter = uid(db), uid(db)
    data = dict(invite_hash=sha256(code.encode()).hexdigest(), object_id=obj, space_id=store.HALL)
    nonce, request = secrets.token_hex(32), secrets.token_hex(16)
    sig = key.sign(identity.message(nonce, 'issue-entry', data, request))
    public = identity.b64(key.public_key().public_bytes_raw())
    proof = f'{identity.PROOF_SCHEME} {nonce} {public} {identity.b64(sig)}'
    handle = identity.verify_request(proof, nonce, 'issue-entry', data, request)
    if not db.execute('SELECT 1 FROM credentials WHERE id=? AND member_id=? AND key_hash=? AND revoked_at IS NULL',
                      (credential, host, bytes.fromhex(handle))).fetchone():
        raise ValueError('invalid opening credential')
    birth(db, letter, 'I', obj)
    db.execute('''INSERT INTO invitations(id,issuer,digest,object_o,destination_s,issued_event)
                  VALUES (?,?,?,?,?,?)''', (letter, host, bytes.fromhex(data['invite_hash']), obj, store.HALL, obj))
    db.execute('INSERT INTO objects(id,deposit) VALUES (?,?)', (obj, letter))
    result = encode(dict(invite_id=letter, object_id=obj, event_id=obj, at=now)).decode()
    db.execute('INSERT INTO receipts VALUES (?,?,149,?,?,?,?)', (obj, host, request, store.request_digest(data), now, result))
    db.execute('''INSERT INTO events(id,action,actor,credential_id,receipt_id,step,object_id,created_at,result)
                  VALUES (?,149,?,?,?,0,?,?,?)''',
               (obj, host, credential, obj, letter, now, encode(dict(invite_id=letter, object_id=obj)).decode()))


def furnish(db, now, public_fund_g):
    db.execute('INSERT INTO rooms(id,kind) VALUES (?,0)', (store.PUBLIC_ROOM,))
    db.executemany("INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,?,?,?,'{}')",
                   ((store.PUBLIC_ROOM, 150, store.PUBLIC_ROOM, now), (store.HALL, 129, store.HALL, now)))
    db.execute("INSERT INTO spaces(space_id,title,version,authority_id) VALUES (?,'大厅',1,?)", (store.HALL, store.HALL))
    space, shell, key = uid(db), uid(db), uid(db)
    facts = dict(title='告示板', object_id=shell, key_id=key, via_space_id=store.HALL)
    db.execute('INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,?,?,?,?)',
               (space, store.ACTION['found-interior'], shell, now, encode(facts).decode()))
    for obj in (shell, key):
        birth(db, obj, 'O', space)
        db.execute('INSERT INTO objects(id,space_id) VALUES (?,?)', (obj, store.HALL))
    db.execute('INSERT INTO fastenings VALUES (?,?)', (shell, key))
    db.execute('INSERT INTO spaces VALUES (?,?,1,?,?)', (space, facts['title'], shell, shell))
    db.execute('INSERT INTO passages(space_id,bearer,acquire) VALUES (?,?,0)', (space, store.HALL))
    if public_fund_g:
        db.execute('INSERT INTO accounts VALUES (?,5,NULL)', (PUBLIC_FUND,))
        db.execute('INSERT INTO objects(id,space_id) VALUES (?,?)', (PUBLIC_FUND, store.HALL))
        db.execute('INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,0,?,?,?)',
                   (PUBLIC_FUND, PUBLIC_FUND, now, encode({'amount_g': public_fund_g}).decode()))
        transfer(db, PUBLIC_FUND, 'seed_fund', PUBLIC_FUND, ISSUANCE, PUBLIC_FUND, public_fund_g)


def initialize(directory: Path, *, clock=utc_now, public_fund_g=None, daily_g=DAILY_G,
               unclaimed_cap_g=UNCLAIMED_CAP_G, host_key_hash=None):
    amounts = (daily_g, unclaimed_cap_g)
    if any(type(n) is not int or not 0 < n <= MAX_G for n in amounts):
        raise ValueError(f'income and cap must be integers between 1 and {MAX_G}')
    starter = host_key_hash is None
    if public_fund_g is None:
        public_fund_g = store.INITIAL_FUND_G if starter else 0
    if type(public_fund_g) is not int or not 0 <= public_fund_g <= MAX_G or (not starter and public_fund_g):
        raise ValueError('invalid public fund for this layout')
    if not starter and len(bytes.fromhex(host_key_hash)) != 32:
        raise ValueError('expected host key fingerprint')
    directory.mkdir(mode=0o700)
    if starter:
        key = starter_key(directory / 'host.key')
        host_key_hash = identity.fingerprint(key.public_key())
    path = directory / DB_NAME
    private_file(path).close()
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA foreign_keys=ON')
        create_schema(db)
        now = epoch_ms(clock())
        node, guild = secrets.randbelow(2**63 - 1) + 1, secrets.randbelow(2**63 - 1) + 1
        # Reserve the trial ledger's endpoints and optional layout addresses.
        reserved = max(ISSUANCE, CONSUMED, PUBLIC_FUND, store.PUBLIC_ROOM, store.HALL)
        db.execute('INSERT INTO world VALUES (1,?,?,?,?,0,?,?,?,?,?,?)',
                   (node, guild, reserved + 1, reserved, store.INCOME_POLICY, store.CONTRACT_RULES,
                    public_fund_g, *amounts, now))
        host, credential = store.register(db, bytes.fromhex(host_key_hash), now)
        db.execute('INSERT INTO participation VALUES (?,?)', (host, host))
        db.execute('INSERT INTO accounts VALUES (?,0,?)', (host, host))
        for endpoint, kind in ((ISSUANCE, 4), (CONSUMED, 6)):
            birth(db, endpoint, 'A', host)
            db.execute('INSERT INTO accounts VALUES (?,?,NULL)', (endpoint, kind))
        if starter:
            furnish(db, now, public_fund_g)
            first_invitation(db, now, host, credential, key, create_invite(directory / 'root.invite'))
        check_database(db)
        db.commit()
    ownership.initialize(directory, f'{node:016x}', f'{guild:016x}')
