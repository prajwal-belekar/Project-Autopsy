import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Isolated test database — must be set before app modules import settings.
TEST_DB = BACKEND_DIR / "test_project_autopsy.db"
os.environ.setdefault("DATABASE_URL", f"sqlite:///{TEST_DB.as_posix()}")
if TEST_DB.exists():
    TEST_DB.unlink()
