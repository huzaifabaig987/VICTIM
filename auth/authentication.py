
import json
from pathlib import Path
from werkzeug.security import check_password_hash


USERS_FILE = (
    Path(__file__).resolve().parent.parent
    / "data"
    / "users.json"
)

ALLOWED_ROLES = {"team_lead", "customer"}


def verify_login(username, password):
    """
    Validate login credentials against trusted server-side accounts.

    Security controls:
    - Never trust roles supplied by the browser.
    - Accept only approved account roles.
    - Validate account structure.
    - Never expose password hashes to the application session.
    - Reject malformed or invalid credentials safely.
    """

    if not isinstance(username, str):
        return None

    if not isinstance(password, str):
        return None

    username = username.strip()

    if not username or not password:
        return None

    if len(username) > 64 or len(password) > 1024:
        return None

    if not USERS_FILE.is_file():
        return None

    try:
        with USERS_FILE.open("r", encoding="utf-8") as file:
            users = json.load(file)

    except (OSError, json.JSONDecodeError):
        return None

    if not isinstance(users, list):
        return None

    for account in users:

        if not isinstance(account, dict):
            continue

        stored_username = account.get("username")
        stored_hash = account.get("password_hash")
        stored_role = account.get("role")

        if not isinstance(stored_username, str):
            continue

        if stored_username != username:
            continue

        if not isinstance(stored_hash, str) or not stored_hash:
            return None

        if stored_role not in ALLOWED_ROLES:
            return None

        try:
            password_valid = check_password_hash(
                stored_hash,
                password
            )
        except (ValueError, TypeError):
            return None

        if not password_valid:
            return None

        return {
            "username": stored_username,
            "role": stored_role,
            "customer_id": account.get("customer_id"),
            "department": account.get("department"),
            "employee_id": account.get("employee_id")
        }

    return None
