"""Tenant-bound management accounts for the V7 owner console."""

from __future__ import annotations

import secrets
from typing import Any, Dict, List

from retrieval.storage import Storage


ACCOUNT_FILE = "owner_accounts.json"
MANAGED_ROLES = {"business_owner", "business_staff"}
STAFF_PERMISSIONS = {
    'analytics.read', 'conversations.read', 'customers.read', 'offerings.read', 'offerings.write',
    'offers.read', 'offers.write', 'users.read', 'roles.read', 'business_settings.read',
    'business_settings.write', 'integrations.read', 'health.read', 'errors.read',
    'view_costs', 'view_subscriptions', 'service.pause', 'conversations.reply',
}


def validated_permissions(value):
    if not isinstance(value, list) or any(not isinstance(item, str) or item not in STAFF_PERMISSIONS for item in value):
        raise ValueError('invalid_account_permissions')
    return sorted(set(value))
_EMAIL_LOCAL = frozenset("abcdefghijklmnopqrstuvwxyz0123456789.!#$%&'*+/=?^_`{|}~-")
_EMAIL_LABEL = frozenset('abcdefghijklmnopqrstuvwxyz0123456789-')


def valid_account_email(value: object) -> bool:
    """Bounded, non-regex validation shared by signup and recovery flows.

    Preserve the existing account policy allowing long ASCII local parts; the
    stricter business-channel validator has its own 64-character local limit.
    """
    if not isinstance(value, str) or len(value) > 254 or value.count('@') != 1:
        return False
    local, domain = value.split('@')
    labels = domain.split('.')
    return (bool(local) and all(char in _EMAIL_LOCAL for char in local)
            and len(labels) >= 2 and all(label and all(char in _EMAIL_LABEL for char in label)
                                        for label in labels))


class AccountService:
    def __init__(self, storage: Storage):
        self.storage = storage

    def list_accounts(self, tenant: str) -> List[Dict[str, Any]]:
        return [self._public_account(account) for account in self._accounts(tenant)]

    def create_account(self, tenant: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        email = str(payload.get("email") or "").strip().lower()
        password = str(payload.get("password") or "")
        roles = self._roles(payload.get("roles"))

        if len(email) > 254 or not valid_account_email(email):
            raise ValueError("invalid_account_email")
        if len(password) < 12 or len(password) > 256:
            raise ValueError("password_must_be_at_least_12_characters")

        from service.security import hash_password

        account = {
            "id": f"account:{secrets.token_urlsafe(12)}",
            "email": email,
            "password_hash": hash_password(password),
            "roles": roles,
            "active": True,
            "permissions": validated_permissions(payload.get('permissions', [])),
        }
        if 'permissions' in payload and 'business_owner' in roles:
            account['permissions_version'] = 1
        with self.storage.write_lock(tenant):
            accounts = self._accounts(tenant)
            if any(secrets.compare_digest(str(stored.get("email") or "").lower().encode('utf-8'),
                                          email.encode('utf-8')) for stored in accounts):
                raise ValueError("account_already_exists")
            self._check_staff_allowance(tenant, accounts, account)
            self.storage._write_json(tenant, ACCOUNT_FILE, [*accounts, account])
        return self._public_account(account)

    def get_account(self, tenant: str, account_id: str) -> Dict[str, Any] | None:
        wanted = str(account_id or "").strip()
        if not wanted:
            return None
        for account in self._accounts(tenant):
            if secrets.compare_digest(str(account.get("id") or "").encode('utf-8'), wanted.encode('utf-8')):
                return account
        return None

    def update_account(self, tenant: str, account_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Update a tenant account without returning credential material."""
        wanted = str(account_id or "").strip()
        if not wanted or len(wanted) > 256:
            raise ValueError("invalid_account_id")
        if not isinstance(payload, dict):
            raise ValueError("account_payload_must_be_object")

        has_active = "active" in payload
        password = str(payload.get("password") or "")
        if not has_active and not password and 'permissions' not in payload:
            raise ValueError("account_update_required")
        if has_active and not isinstance(payload.get("active"), bool):
            raise ValueError("invalid_account_active")
        if password and (len(password) < 12 or len(password) > 256):
            raise ValueError("password_must_be_at_least_12_characters")

        with self.storage.write_lock(tenant):
            accounts = self._accounts(tenant)
            for index, stored in enumerate(accounts):
                if not secrets.compare_digest(str(stored.get("id") or "").encode('utf-8'), wanted.encode('utf-8')):
                    continue
                updated = dict(stored)
                # Re-enabling an account or restoring an old permission set must
                # not resurrect sessions issued before the intervening change.
                updated['credential_version'] = secrets.token_hex(16)
                if 'permissions' in payload:
                    updated['permissions'] = validated_permissions(payload['permissions'])
                    if 'business_owner' in updated.get('roles', []):
                        updated['permissions_version'] = 1
                if has_active:
                    updated["active"] = payload["active"]
                if password:
                    from service.security import hash_password

                    updated["password_hash"] = hash_password(password)
                self._check_staff_allowance(tenant, accounts, updated, previous=stored)
                accounts[index] = updated
                self.storage._write_json(tenant, ACCOUNT_FILE, accounts)
                break
            else:
                raise ValueError("account_not_found")

        # Credential revisions already invalidate access. Revoke devices after
        # committing the document so reset and management writers use the same
        # lock order and cannot deadlock across the two SQLite stores.
        from service.trusted_devices import revoke_account
        revoke_account({**updated, 'tenant': self.storage.canonical_tenant_key(tenant)})
        return self._public_account(updated)

    @staticmethod
    def _staff_seat(account: Dict[str, Any]) -> bool:
        roles = account.get("roles") or []
        return (account.get("active") is not False and "business_staff" in roles
                and "business_owner" not in roles)

    def _check_staff_allowance(self, tenant, accounts, proposed, *, previous=None):
        """Check new active staff seats while the caller holds the tenant lock."""
        if not self._staff_seat(proposed) or (previous is not None and self._staff_seat(previous)):
            return
        from service.subscriptions import configured_plan
        plan = configured_plan(self.storage.canonical_tenant_key(tenant))
        if plan is not None and sum(self._staff_seat(account) for account in accounts) >= plan['staff']:
            raise ValueError("staff_account_limit_reached")

    def _accounts(self, tenant: str) -> List[Dict[str, Any]]:
        try:
            raw = self.storage.read_json(tenant, ACCOUNT_FILE)
        except FileNotFoundError:
            return []
        if not isinstance(raw, list) or any(not isinstance(account, dict) for account in raw):
            raise ValueError("invalid_account_store")
        return [dict(account) for account in raw]

    @staticmethod
    def _roles(value: Any) -> List[str]:
        roles = value if isinstance(value, list) else []
        normalized = sorted({str(role).strip().lower() for role in roles if str(role).strip()})
        if not normalized or not set(normalized).issubset(MANAGED_ROLES):
            raise ValueError("invalid_account_roles")
        return normalized

    @staticmethod
    def _public_account(account: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": str(account.get("id") or ""),
            "email": str(account.get("email") or ""),
            "roles": [str(role) for role in account.get("roles") or []],
            "active": account.get("active") is not False,
            "permissions": [permission for permission in account.get('permissions', []) if permission in STAFF_PERMISSIONS],
        }
