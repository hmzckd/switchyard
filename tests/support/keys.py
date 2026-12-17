import uuid
from typing import Any

from switchyard.config import Settings
from switchyard.keys.records import KeyRecord
from switchyard.keys.secrets import hash_key

ADMIN_KEY = "test-admin-key-0123456789"
TEST_KEY = "sk-sy-test0000000000000000000000000000000000000"
EVERY_ALIAS = frozenset(
    {"cloud-sim", "chat-smart", "faq", "broken", "embed", "with-backup", "embed-with-backup"}
)


def make_settings(**overrides: Any) -> Settings:
    return Settings(
        _env_file=None, admin_key=ADMIN_KEY, **{"usage_flush_seconds": 0.01, **overrides}
    )


def key_record(**overrides: Any) -> KeyRecord:
    fields: dict[str, Any] = {
        "id": uuid.uuid7(),
        "name": "tests",
        "prefix": TEST_KEY[:10],
        "allowed_aliases": EVERY_ALIAS,
        "rpm_limit": 60,
        "daily_token_limit": 200_000,
        "max_concurrent_streams": 4,
        "revoked": False,
    }
    return KeyRecord(**{**fields, **overrides})


class StaticKeys:
    def __init__(self, keys: dict[str, KeyRecord] | None = None) -> None:
        self.records = {hash_key(key): record for key, record in (keys or {}).items()}
        self.records.setdefault(hash_key(TEST_KEY), key_record())
        self.lookups = 0

    async def find(self, key_hash: str) -> KeyRecord | None:
        self.lookups += 1
        return self.records.get(key_hash)


def auth(key: str = TEST_KEY) -> dict[str, str]:
    return {"authorization": f"Bearer {key}"}
