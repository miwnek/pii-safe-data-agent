import sys
from pathlib import Path

# The eval scripts live in eval/ (not a package); make them importable for tests.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
