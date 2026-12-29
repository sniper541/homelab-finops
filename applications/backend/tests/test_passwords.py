import pytest

from app.passwords import hash_password, verify_password


def test_password_hashes_use_unique_salts_and_round_trip():
    password = "тестовый пароль с пробелами"
    first_hash = hash_password(password)
    second_hash = hash_password(password)

    assert first_hash.startswith("$argon2id$")
    assert second_hash.startswith("$argon2id$")
    assert first_hash != second_hash
    assert verify_password(password, first_hash)
    assert verify_password(password, second_hash)
    assert not verify_password(password + " ", first_hash)


@pytest.mark.parametrize("stored_hash", ["", "legacy", "$argon2id$invalid", "$argon2i$invalid"])
def test_verify_rejects_bad_hashes(stored_hash):
    assert not verify_password("test password", stored_hash)
