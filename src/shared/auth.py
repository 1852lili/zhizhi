"""Account authentication and browser session helpers."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from pathlib import Path

SESSION_SECONDS = 7 * 24 * 60 * 60
ITERATIONS = 600_000
COOKIE_NAME = 'zhizhi_session'


def _password_hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, ITERATIONS)
    return f'pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}'


def _password_matches(password, stored):
    try:
        algorithm, rounds, salt, expected = stored.split('$')
        if algorithm != 'pbkdf2_sha256' or not 100_000 <= int(rounds) <= 2_000_000:
            return False
        actual = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(actual, bytes.fromhex(expected))
    except (ValueError, AttributeError):
        return False


def register(root, name, email, password):
    from src.shared.pg_storage import register as operation
    return operation(name, email, password)


def login(root, email, password):
    from src.shared.pg_storage import login as operation
    return operation(email, password)


def provision_admin(root, username, password):
    from src.shared.pg_storage import provision_admin as operation
    return operation(username, password)


def list_users(root):
    from src.shared.pg_storage import list_users as operation
    return operation()


def user_from_cookie(root, cookie_header):
    from src.shared.pg_storage import user_from_cookie as operation
    return operation(cookie_header)


def logout(root, cookie_header):
    from src.shared.pg_storage import logout as operation
    return operation(cookie_header)


def storage_root(root, user):
    if user['legacyOwner']:
        return Path(root)
    path = Path(root) / 'data' / 'users' / user['id']
    path.mkdir(parents=True, exist_ok=True)
    return path
