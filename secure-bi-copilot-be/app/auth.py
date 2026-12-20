"""First-party authentication and tenant user management."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import time
from functools import lru_cache
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .config import get_settings
from .db import engine
from .secure_demo import Actor, actor_from_email

logger = logging.getLogger(__name__)

DEMO_PASSWORD = "Demo!2026"
DEMO_EMAIL_DOMAIN = "@example.test"
PBKDF2_ITERATIONS = 310_000

# Roles each administrator may assign. A security administrator cannot create
# accounts that would see more data than they can (payroll), or a tenant admin.
ASSIGNABLE_ROLES = {
    "tenant_admin": {"sales_manager", "operations_manager", "hr_manager", "security_admin", "tenant_admin"},
    "security_admin": {"sales_manager", "operations_manager", "security_admin"},
}


class AuthenticationError(Exception):
    """The request has no valid session."""


class AccountExistsError(ValueError):
    """The email address is already registered."""


def _password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)
    return f"{salt.hex()}${digest.hex()}"


def _verify_password(password: str, encoded: str) -> bool:
    salt_hex, expected = encoded.split("$", 1)
    actual = _password_hash(password, bytes.fromhex(salt_hex)).split("$", 1)[1]
    return hmac.compare_digest(actual, expected)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    # Verified against when the email is unknown, so both paths cost the same.
    return _password_hash(os.urandom(16).hex())


def _secret() -> bytes:
    return get_settings().signing_secret


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _token(email: str) -> str:
    payload = f"{email}|{int(time.time()) + get_settings().token_ttl_seconds}".encode()
    signature = hmac.new(_secret(), payload, hashlib.sha256).digest()
    # Encode each part independently. A raw HMAC is arbitrary bytes and can
    # contain '.', so using '.' as a delimiter before Base64 encoding makes a
    # subset of otherwise valid tokens impossible to decode.
    return f"{_b64(payload)}.{_b64(signature)}"


def _decode_token(token: str) -> str:
    try:
        encoded_payload, encoded_signature = token.split(".", 1)
        payload = _unb64(encoded_payload)
        signature = _unb64(encoded_signature)
    except (ValueError, UnicodeError) as exc:
        raise AuthenticationError("Invalid session token") from exc
    if not hmac.compare_digest(signature, hmac.new(_secret(), payload, hashlib.sha256).digest()):
        raise AuthenticationError("Invalid session token")
    try:
        email, expires_at = payload.decode().rsplit("|", 1)
        expiry = int(expires_at)
    except (UnicodeError, ValueError) as exc:
        raise AuthenticationError("Invalid session token") from exc
    if expiry < time.time():
        raise AuthenticationError("Session expired")
    return email


def normalize_email(email: str) -> str:
    return email.strip().lower()


def initialize_auth() -> None:
    """Idempotent migration, plus demo passwords for seeded users when enabled."""
    settings = get_settings()
    with engine().begin() as connection:
        connection.execute(
            text("""
            CREATE TABLE IF NOT EXISTS auth_accounts (
                user_id UUID PRIMARY KEY REFERENCES app_users(user_id) ON DELETE CASCADE,
                password_hash TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        )
        if not settings.demo_accounts_enabled:
            return
        users = (
            connection.execute(
                text("""
                SELECT u.user_id FROM app_users u
                LEFT JOIN auth_accounts a ON a.user_id = u.user_id
                WHERE a.user_id IS NULL AND u.email LIKE :pattern
            """),
                {"pattern": f"%{DEMO_EMAIL_DOMAIN}"},
            )
            .mappings()
            .all()
        )
        if not users:
            return
        password_hash = _password_hash(DEMO_PASSWORD)
        for row in users:
            connection.execute(
                text("""
                    INSERT INTO auth_accounts (user_id, password_hash) VALUES (:user_id, :password_hash)
                    ON CONFLICT (user_id) DO NOTHING
                """),
                {"user_id": row["user_id"], "password_hash": password_hash},
            )
        logger.warning("Demo accounts enabled: %d seeded users can sign in with the shared demo password", len(users))


def login(email: str, password: str) -> tuple[str, Actor]:
    email = normalize_email(email)
    with engine().connect() as connection:
        row = (
            connection.execute(
                text("""
                SELECT a.password_hash FROM auth_accounts a JOIN app_users u ON u.user_id = a.user_id
                WHERE u.email = :email AND u.status = 'active'
            """),
                {"email": email},
            )
            .mappings()
            .first()
        )
    valid = _verify_password(password, row["password_hash"] if row else _dummy_hash())
    actor = actor_from_email(email) if row and valid else None
    if actor is None:
        raise AuthenticationError("Email or password is incorrect")
    return _token(actor.email), actor


def actor_from_bearer(authorization: str | None) -> Actor:
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthenticationError("Sign in is required")
    actor = actor_from_email(_decode_token(authorization[7:].strip()))
    if actor is None:
        raise AuthenticationError("This account is no longer active")
    return actor


def register_company(company_name: str, email: str, display_name: str, password: str) -> tuple[str, Actor]:
    if not get_settings().self_registration_enabled:
        raise PermissionError("Self-service company registration is disabled")
    email = normalize_email(email)
    tenant_id, user_id = str(uuid4()), str(uuid4())
    try:
        with engine().begin() as connection:
            if connection.execute(text("SELECT 1 FROM app_users WHERE email = :email"), {"email": email}).first():
                raise AccountExistsError("This email is already registered")
            connection.execute(
                text("""INSERT INTO tenants (tenant_id, tenant_name, industry, plan, created_at)
                    VALUES (:tenant_id, :tenant_name, 'Business services', 'trial', NOW())"""),
                {"tenant_id": tenant_id, "tenant_name": company_name.strip()},
            )
            connection.execute(
                text("""INSERT INTO app_users (user_id, tenant_id, email, display_name, status, created_at)
                    VALUES (:user_id, :tenant_id, :email, :display_name, 'active', NOW())"""),
                {"user_id": user_id, "tenant_id": tenant_id, "email": email, "display_name": display_name.strip()},
            )
            connection.execute(
                text("""INSERT INTO user_role_assignments (user_id, role_id)
                    SELECT :user_id, role_id FROM roles WHERE role_name = 'tenant_admin'"""),
                {"user_id": user_id},
            )
            connection.execute(
                text("INSERT INTO auth_accounts (user_id, password_hash) VALUES (:user_id, :password_hash)"),
                {"user_id": user_id, "password_hash": _password_hash(password)},
            )
    except IntegrityError as exc:  # Two sign-ups racing for the same email.
        raise AccountExistsError("This email is already registered") from exc
    actor = actor_from_email(email)
    if actor is None:
        raise RuntimeError("The new account could not be loaded")
    return _token(email), actor


def invite_user(actor: Actor, email: str, display_name: str, role: str, password: str) -> None:
    assignable = ASSIGNABLE_ROLES.get(actor.role)
    if assignable is None:
        raise PermissionError("Only a tenant administrator can invite users")
    if role not in assignable:
        raise PermissionError("Your role cannot assign this role")
    email = normalize_email(email)
    user_id = str(uuid4())
    try:
        with engine().begin() as connection:
            if connection.execute(text("SELECT 1 FROM app_users WHERE email = :email"), {"email": email}).first():
                raise AccountExistsError("This email is already registered")
            role_id = connection.execute(
                text("SELECT role_id FROM roles WHERE role_name = :role"), {"role": role}
            ).scalar()
            if not role_id:
                raise ValueError("Unknown role")
            connection.execute(
                text("""INSERT INTO app_users (user_id, tenant_id, email, display_name, status, created_at)
                    VALUES (:user_id, :tenant_id, :email, :display_name, 'active', NOW())"""),
                {
                    "user_id": user_id,
                    "tenant_id": actor.tenant_id,
                    "email": email,
                    "display_name": display_name.strip(),
                },
            )
            connection.execute(
                text("INSERT INTO user_role_assignments (user_id, role_id) VALUES (:user_id, :role_id)"),
                {"user_id": user_id, "role_id": role_id},
            )
            connection.execute(
                text("INSERT INTO auth_accounts (user_id, password_hash) VALUES (:user_id, :password_hash)"),
                {"user_id": user_id, "password_hash": _password_hash(password)},
            )
    except IntegrityError as exc:
        raise AccountExistsError("This email is already registered") from exc


def tenant_users(actor: Actor) -> list[dict]:
    if actor.role not in ASSIGNABLE_ROLES:
        raise PermissionError("Administrator access is required")
    with engine().connect() as connection:
        return [
            dict(row)
            for row in connection.execute(
                text("""
                    SELECT u.email, u.display_name, u.status,
                           string_agg(r.role_name, ', ' ORDER BY r.role_name) AS role_name
                    FROM app_users u
                    JOIN user_role_assignments ura ON ura.user_id = u.user_id
                    JOIN roles r ON r.role_id = ura.role_id
                    WHERE u.tenant_id = :tenant_id
                    GROUP BY u.user_id, u.email, u.display_name, u.status, u.created_at
                    ORDER BY u.created_at DESC
                """),
                {"tenant_id": actor.tenant_id},
            ).mappings()
        ]
