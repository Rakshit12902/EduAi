"""Bootstrap isolated dummy environment BEFORE importing any `app.*` module.

Changes cwd to `backend/tests/` (which has no `.env` file) and overwrites required
env vars with dummy values so unit tests never touch `backend/.env` or external services.
"""

import os
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
BACKEND_DIR = TESTS_DIR.parent

_DUMMY_ENV = {
    "DATABASE_URL": "postgresql+asyncpg://test:test@127.0.0.1:5432/eduai_unit_test",
    "SUPABASE_URL": "https://example.supabase.co",
    "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
    "SUPABASE_JWT_SECRET": "unit-test-jwt-secret-key-0123456789",
    "GROQ_API_KEY": "gsk_unit_test_dummy",
    "GEMINI_API_KEY": "gm_unit_test_dummy",
    "REDIS_URL": "",
    "QDRANT_URL": "http://127.0.0.1:6333",
    "QDRANT_API_KEY": "qdrant_unit_test_dummy",
    "AWS_BUCKET_NAME": "eduai-unit-test-bucket",
    "AWS_REGION": "us-east-1",
    "AWS_ACCESS_KEY_ID": "test-access-key",
    "AWS_SECRET_ACCESS_KEY": "test-secret-key",
    "RAG_MIN_SCORE": "0.42",
    "YOUTUBE_PROXY_URL": "",
    "SUPADATA_API_KEY": "",
    "MAX_VIDEO_DURATION_SECONDS": "5400",
    "MAX_GEMINI_VIDEO_DURATION_SECONDS": "1800",
}

_BOOTSTRAPPED = False


def bootstrap_test_env() -> None:
    """Apply isolated test environment once before importing backend modules."""
    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return
    os.chdir(str(TESTS_DIR))
    backend_str = str(BACKEND_DIR)
    if backend_str not in sys.path:
        sys.path.insert(0, backend_str)
    for key, value in _DUMMY_ENV.items():
        os.environ[key] = value
    _BOOTSTRAPPED = True
