"""Run the bundled client without changing the caller's working directory."""

from pathlib import Path
import sys

if sys.version_info < (3, 11):
    sys.exit('Yonder requires Python 3.11 or newer.')

scripts = Path(__file__).resolve().parent
if not (scripts / 'yonder' / '__main__.py').is_file():
    sys.exit('Incomplete Yonder skill. Reinstall the entire skill directory.')

# With python -I neither the working directory nor PYTHONPATH supplies the client.
sys.path.insert(0, str(scripts))
try:
    from yonder.__main__ import main
except ImportError as exc:
    if not (exc.name or '').startswith('cryptography'):
        raise
    sys.exit('Yonder needs cryptography with ML-DSA, ML-KEM and HPKE support. '
             'Install scripts/requirements.txt in a private venv as described in SKILL.md.')

sys.exit(main())
