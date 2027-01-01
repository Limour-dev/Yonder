"""Create the physical epoch. Publish an entire private directory in one rename."""
from contextlib import closing, nullcontext
from hashlib import sha256
import os
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory

from cryptography.hazmat.primitives.asymmetric import mldsa, mlkem
from skills.yonder.scripts.client.performance import Player
from skills.yonder.scripts.client.ydr import LIMIT, library

from . import audit, identity, income, ownership, store
from .common import DAY_MS, encode, epoch_ms
from .schema import create_schema
from .secret_files import create_invite, private_file
from .service import invoke
from .store import DAILY_G, DB_NAME, MAX_G, UNCLAIMED_CAP_G, birth, check_database, utc_now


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
        stream.flush()
        os.fsync(stream.fileno())
    return key


def live(directory, db, key, host, source, filename, parameters):
    world = db.execute('SELECT * FROM world').fetchone()
    public = identity.b64(key.public_key().public_bytes_raw())
    at = world['created_at']

    def send(member, action, data, request):
        nonce = secrets.token_hex(32)
        sig = key.sign(identity.message(nonce, action, data, request))
        proof = f'{identity.PROOF_SCHEME} {nonce} {public} {identity.b64(sig)}'
        handle = identity.verify_request(proof, nonce, action, data, request)
        try:
            result = invoke(directory, handle, action, data, request, clock=lambda: at, connection=nullcontext(db))
        except store.Problem as err:
            raise store.Problem(err.code, f'{action}: {err.hint}', err.status) from err
        finally:
            db.rollback()  # End read snapshots. Each successful write committed its own receipt.
        return 200, result

    stride = max(1, world['unclaimed_cap_g'] // world['daily_g']) * DAY_MS
    while at < world['opened_at']:
        at = min(at + stride, world['opened_at'])
        amount = income.status(db, host, at)['pending_g']
        send(host, 'claim-ubi', dict(amount_g=amount), f'claim:{at}')

    def decide(plan):
        # init authorizes the selected whole C. No path or secret comes from the work.
        attachments = {}
        if plan.forms[0].operation == 'invite':
            if len(plan.forms) != 1:
                raise ValueError('only the final step may issue an invitation')
            code = create_invite(directory / 'root.invite')
            attachments['invite_hash'] = sha256(code.encode()).hexdigest()
        pairs = ['确认=' + plan.consent] if plan.consent else []
        return pairs, secrets.token_hex(16), attachments

    player = Player((world['node_id'], world['guild_id']), f'{host:016x}', send)
    receipt = player.play(source, filename, parameters, decide, scratch=directory.parent)
    if 'invite_id' not in receipt:
        raise ValueError('expected a final invitation receipt')


def initialize(directory: Path, *, clock=utc_now, history_days=None, daily_g=DAILY_G,
               unclaimed_cap_g=UNCLAIMED_CAP_G, host_key_hash=None, genesis=None, parameters=None):
    if os.path.lexists(directory):
        raise FileExistsError('choose a new directory')
    amounts = (daily_g, unclaimed_cap_g)
    if any(type(n) is not int or not 0 < n <= MAX_G for n in amounts):
        raise ValueError(f'income and cap must be integers between 1 and {MAX_G}')
    starter = host_key_hash is None
    if history_days is None:
        history_days = 10 if starter else 0
    if type(history_days) is not int or not 0 <= history_days <= 3660:
        raise ValueError('invalid history length')
    if not starter and (history_days or genesis or parameters or len(bytes.fromhex(host_key_hash)) != 32):
        raise ValueError('an external fingerprint can only establish a bare epoch')
    if parameters is not None and (not isinstance(parameters, dict) or any(
            not isinstance(k, str) or not k.isidentifier() or type(v) not in (str, int) for k, v in parameters.items())):
        raise ValueError('expected named text or integer parameters')
    if starter:
        filename = str('genesis' if genesis is None else genesis)
        if filename.endswith('.ydr'):
            with Path(filename).open('rb') as stream:
                source = stream.read(LIMIT + 1).decode()
        else:
            source = library(filename)
    now = epoch_ms(clock())
    start = now - history_days * DAY_MS
    if start <= 0:
        raise ValueError('world epoch must be positive')
    node, guild = secrets.randbelow(2**63 - 1) + 1, secrets.randbelow(2**63 - 1) + 1
    with TemporaryDirectory(dir=directory.parent, prefix='.opening-') as tmp:
        stage = Path(tmp) / 'private'
        stage.mkdir(mode=0o700)
        if starter:
            key = starter_key(stage / 'host.key')
            host_key_hash = identity.fingerprint(key.public_key())
        path = stage / DB_NAME
        private_file(path).close()
        with closing(sqlite3.connect(path, isolation_level=None, factory=store.Connection)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA foreign_keys=ON')
            create_schema(db)
            # Membership is residence in the first U's own interior, not an arrival destination.
            home = 1
            db.execute('INSERT INTO world VALUES (1,?,?,?,?,?,0,?,?,?,?,?,?)',
                       (node, guild, home + 1, home, home, store.INCOME_POLICY,
                        store.CONTRACT_RULES, now, *amounts, start))
            host, _ = store.register(db, bytes.fromhex(host_key_hash), start)
            birth(db, home, 'S', host)
            db.execute("INSERT INTO spaces VALUES (?,'',1,?,?)", (home, host, host))
            db.execute('INSERT INTO stays VALUES (?,?,?,?,1,0,NULL)', (home, host, host, start))
            db.commit()
        with store.connect(stage) as db:
            if starter:
                live(stage, db, key, host, source, filename, parameters)
            db.execute('BEGIN')
            check_database(db)
            audit.verify(db)
        ownership.initialize(stage, f'{node:016x}', f'{guild:016x}')
        store.sync_directory(stage)
        if os.path.lexists(directory):
            raise FileExistsError('choose a new directory')
        stage.rename(directory)
        store.sync_directory(directory.parent)
