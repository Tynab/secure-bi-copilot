"""Test configuration.

Unit tests need nothing else. Integration tests run when TEST_DATABASE_URL
points at a database created from db/init (owner role) and
TEST_ANALYTICS_DATABASE_URL at the same database as secure_bi_reader.
"""

import os

os.environ.setdefault("APP_ENV", "development")
os.environ["REDIS_URL"] = os.getenv("TEST_REDIS_URL", "")
os.environ.setdefault("AUTH_SECRET", "test-only-secret-with-enough-length-0123456789")
os.environ["AUTH_RATE_LIMIT_PER_MINUTE"] = "1000"
os.environ["API_RATE_LIMIT_PER_MINUTE"] = "1000"
os.environ["LLM_RATE_LIMIT_PER_MINUTE"] = "1000"

if os.getenv("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
    os.environ["ANALYTICS_DATABASE_URL"] = os.getenv("TEST_ANALYTICS_DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    os.environ["DEMO_ACCOUNTS_ENABLED"] = "true"
    os.environ["SELF_REGISTRATION_ENABLED"] = "true"
    os.environ["OPENAI_API_KEY"] = "test-key-not-used"
