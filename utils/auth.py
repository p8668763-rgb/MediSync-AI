from collections.abc import Mapping
import unicodedata


ALLOWED_MUTATION_ROLES = frozenset({
    "admin",
    "inventory_manager",
    "transfer_approver",
})


def _role_assignment(role_mapping, email):
    if not isinstance(email, str) or not email.strip() or not isinstance(role_mapping, Mapping):
        return None
    normalized_email = email.strip().casefold()
    for configured_email, assignment in role_mapping.items():
        if (
            isinstance(configured_email, str)
            and configured_email.strip().casefold() == normalized_email
        ):
            return assignment
    return None


def _roles_and_hospitals(assignment):
    if isinstance(assignment, str):
        roles = [assignment]
        hospitals = None
    elif isinstance(assignment, (list, tuple, set)):
        roles = list(assignment)
        hospitals = None
    elif isinstance(assignment, Mapping):
        raw_roles = assignment.get("roles", [])
        if isinstance(raw_roles, str):
            roles = [raw_roles]
        elif isinstance(raw_roles, (list, tuple, set)):
            roles = list(raw_roles)
        else:
            roles = []
        raw_hospitals = assignment.get("hospitals")
        if isinstance(raw_hospitals, str):
            hospitals = [raw_hospitals]
        elif isinstance(raw_hospitals, (list, tuple, set)):
            hospitals = list(raw_hospitals)
        else:
            hospitals = None
    else:
        return [], None
    normalized_roles = {
        role.strip().casefold()
        for role in roles
        if isinstance(role, str)
        and role.strip().casefold() in ALLOWED_MUTATION_ROLES
    }
    if hospitals is None:
        normalized_hospitals = None
    elif isinstance(hospitals, (list, tuple, set)):
        normalized_hospitals = set(hospitals)
    else:
        normalized_hospitals = set()
    return normalized_roles, normalized_hospitals


def _normalize_hospital(value):
    if not isinstance(value, str):
        return None
    normalized = unicodedata.normalize("NFKC", value.strip()).casefold()
    return normalized or None


def _canonical_hospitals(auth_context):
    raw_names = auth_context.get("hospital_names")
    if not isinstance(raw_names, (list, tuple, set)):
        return (), {}
    names = []
    normalized_to_names = {}
    for raw_name in raw_names:
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        normalized = _normalize_hospital(raw_name)
        if normalized is None:
            continue
        names.append(raw_name.strip())
        normalized_to_names.setdefault(normalized, set()).add(raw_name.strip())
    return tuple(names), normalized_to_names


def _canonical_hospital(value, auth_context):
    normalized = _normalize_hospital(value)
    if normalized is None:
        return None
    names, normalized_to_names = _canonical_hospitals(auth_context)
    if len(names) == 0:
        return None
    matches = normalized_to_names.get(normalized, set())
    if len(matches) != 1:
        return None
    return next(iter(matches))


def has_role(email, role_mapping, required_role):
    if not isinstance(required_role, str) or not required_role.strip():
        return False
    assignment = _role_assignment(role_mapping, email)
    roles, _ = _roles_and_hospitals(assignment)
    return "admin" in roles or required_role.strip().casefold() in roles


def authorize_mutation(auth_context, required_role, hospital=None):
    if not isinstance(required_role, str):
        return {
            "ok": False,
            "code": "forbidden",
            "message": "Permission is not recognized.",
        }
    required_role = required_role.strip().casefold()
    if required_role not in ALLOWED_MUTATION_ROLES or required_role == "admin":
        return {
            "ok": False,
            "code": "forbidden",
            "message": "Permission is not recognized.",
        }
    if not isinstance(auth_context, Mapping):
        return {
            "ok": False,
            "code": "unauthenticated",
            "message": "Authentication is required.",
        }
    if auth_context.get("auth_configured") is not True:
        return {
            "ok": False,
            "code": "demo_read_only",
            "message": "Mutations are disabled outside configured authentication.",
        }
    if auth_context.get("is_authenticated") is not True:
        return {
            "ok": False,
            "code": "unauthenticated",
            "message": "Authentication is required.",
        }
    email = auth_context.get("email")
    if not isinstance(email, str) or not email.strip():
        return {
            "ok": False,
            "code": "unauthenticated",
            "message": "Authentication is required.",
        }
    role_mapping = auth_context.get("role_mapping")
    if not has_role(email, role_mapping, required_role):
        return {
            "ok": False,
            "code": "forbidden",
            "message": "The authenticated account lacks permission.",
        }

    assignment = _role_assignment(role_mapping, email)
    roles, hospitals = _roles_and_hospitals(assignment)
    if "admin" not in roles:
        if hospitals is None or len(hospitals) == 0:
            return {
                "ok": False,
                "code": "hospital_forbidden",
                "message": "The account has no hospital assignment.",
            }
        canonical_hospital_names = _canonical_hospitals(auth_context)[0]
        if canonical_hospital_names:
            canonical_scope = set()
            for configured_hospital in hospitals:
                canonical = _canonical_hospital(configured_hospital, auth_context)
                if canonical is not None:
                    canonical_scope.add(canonical)
            if not canonical_scope:
                return {
                    "ok": False,
                    "code": "hospital_forbidden",
                    "message": "The account has no valid hospital assignment.",
                }
            hospitals = canonical_scope
        if hospital is not None:
            canonical_hospital = _canonical_hospital(hospital, auth_context)
            if canonical_hospital is None or canonical_hospital not in hospitals:
                return {
                    "ok": False,
                    "code": "hospital_forbidden",
                    "message": "The account lacks permission for this hospital.",
                }
    return {
        "ok": True,
        "code": "authorized",
        "email": email.strip(),
        "roles": roles,
        "hospitals": hospitals,
        "message": "Authorized.",
    }
