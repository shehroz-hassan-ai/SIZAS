import sys
from pathlib import Path

# Ensure the backend package is importable regardless of CWD
repo_root = Path(__file__).resolve().parent
if str(repo_root) not in sys.path:
    sys.path.append(str(repo_root))

# Pytest: ignore the entire data directory (workspace copies and test modules)
collect_ignore = [str(repo_root / "data")]
