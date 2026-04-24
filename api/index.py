import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lendingwebsitetest import app, init_db

_initialized = False


def _ensure_init():
    global _initialized
    if not _initialized:
        try:
            init_db()
        except Exception:
            pass
        _initialized = True


_ensure_init()

application = app
