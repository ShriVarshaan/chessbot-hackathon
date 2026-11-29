"""Chess bot hackathon arena: tournament runner, sandbox and display."""
import sys
from pathlib import Path

_KIT = Path(__file__).resolve().parent.parent / "starter_kit"
if str(_KIT) not in sys.path:
    sys.path.insert(0, str(_KIT))

__version__ = "0.1.0"
