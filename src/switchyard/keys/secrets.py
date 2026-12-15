import hashlib
import secrets
import string

KEY_PREFIX = "sk-sy-"
VISIBLE_CHARACTERS = 10
ALPHABET = string.digits + string.ascii_letters


def base62(data: bytes) -> str:
    number = int.from_bytes(data)
    digits = []
    while number:
        number, remainder = divmod(number, 62)
        digits.append(ALPHABET[remainder])
    return "".join(reversed(digits)).rjust(43, "0")


def generate_key() -> str:
    return KEY_PREFIX + base62(secrets.token_bytes(32))


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def visible_prefix(key: str) -> str:
    return key[:VISIBLE_CHARACTERS]
