"""Start the installed Habitat without importing project code."""
from pathlib import Path
import sys

if sys.version_info < (3, 11):
    sys.exit('Habitat requires Python 3.11 or newer.')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.resident import main

sys.exit(main(sys.argv[1:]))
