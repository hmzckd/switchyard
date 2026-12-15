import hashlib
import string

from switchyard.keys.secrets import base62, generate_key, hash_key, visible_prefix

BASE62 = set(string.digits + string.ascii_letters)


def test_a_key_is_the_prefix_and_43_base62_characters() -> None:
    key = generate_key()

    assert key.startswith("sk-sy-")
    assert len(key) == 49
    assert set(key.removeprefix("sk-sy-")) <= BASE62


def test_every_key_is_different() -> None:
    assert len({generate_key() for _ in range(1000)}) == 1000


def test_32_bytes_always_fit_in_43_characters() -> None:
    assert base62(bytes(32)) == "0" * 43
    assert len(base62(b"\xff" * 32)) == 43


def test_base62_keeps_every_bit() -> None:
    data = bytes(range(32))

    assert decode(base62(data)) == int.from_bytes(data)


def test_the_hash_is_sha256_hex() -> None:
    key = "sk-sy-abc"

    assert hash_key(key) == hashlib.sha256(b"sk-sy-abc").hexdigest()
    assert len(hash_key(key)) == 64


def test_the_visible_prefix_is_the_first_ten_characters() -> None:
    assert visible_prefix("sk-sy-AbCdEfGh") == "sk-sy-AbCd"


def decode(text: str) -> int:
    alphabet = string.digits + string.ascii_letters
    number = 0
    for character in text:
        number = number * 62 + alphabet.index(character)
    return number
