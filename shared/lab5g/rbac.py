from fastapi import Header, HTTPException

# Local demo RBAC. Solace-native RBAC is a separate deployment feature.
ROLE_PERMISSIONS: dict[str, set[str]] = {
    "observer": {"read"},
    "operator": {"read", "operate", "inject"},
    "approver": {"read", "operate", "inject", "approve"},
}


def require_permission(permission: str, role: str | None, identity: str | None) -> str:
    normalized = (role or "").strip().lower()
    allowed = ROLE_PERMISSIONS.get(normalized, set())
    if permission not in allowed:
        raise HTTPException(
            status_code=403,
            detail={
                "cause": "FORBIDDEN",
                "message": f"Role '{normalized or 'anonymous'}' cannot {permission}",
            },
        )
    return identity or normalized


def require(permission: str):
    def _dependency(
        x_lab_role: str | None = Header(default=None),
        x_lab_identity: str | None = Header(default=None),
    ) -> str:
        return require_permission(permission, x_lab_role, x_lab_identity)

    return _dependency
