"""Superset config for an OIDC IdP ("iam-mis") whose userinfo returns:
  {'username': ..., 'email': ..., 'fullName': ..., 'brcd': 1050,
   'roles': ['DSP_DATA_VIEWER', 'DSP_RLS_TYPE_KHCN', ...], 'deptcd': '14',
   'deptnm': '...', 'areacd': 'K11', 'area': '...'}
Hostnames are placeholders. Tested on Superset 6.0 with a fake IdP
returning that shape (22/22 checks, 2026-12-09). Setup guide: oidc/README.md.
"""
import logging
import os
import re
import sys
from datetime import timedelta

import oracledb
from flask import g
from flask_appbuilder.security.manager import AUTH_OAUTH
from superset.security import SupersetSecurityManager

logger = logging.getLogger(__name__)

# ============================================================
# SECRETS (Vault Agent file: one KEY====value per line)
# ============================================================

def load_vault_secrets():
    path = "/vault/secrets/superset"
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line_number, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "====" not in line:
                raise RuntimeError(f"Invalid Vault secret format at line {line_number}")
            key, value = line.split("====", 1)
            os.environ[key.strip()] = value.strip()


load_vault_secrets()

CLIENT_SECRET = os.environ["CLIENT_SECRET"]

# ============================================================
# ORACLE: python-oracledb registered as cx_Oracle
# ============================================================

oracledb.version = "8.3.0"
sys.modules["cx_Oracle"] = oracledb

# ============================================================
# SESSION
# ============================================================
# Idle timeout: a logged-in user is logged out after 100 minutes without any
# request. Every request renews the cookie (see _sliding_session), and so does
# dashboard auto-refresh. There is no maximum session length: an active user
# keeps the roles from their last login until they log in again.

PERMANENT_SESSION_LIFETIME = timedelta(minutes=100)
SESSION_REFRESH_EACH_REQUEST = True
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_USE_SIGNER = True
SESSION_COOKIE_SAMESITE = "Lax"


def FLASK_APP_MUTATOR(app):
    # SESSION_REFRESH_EACH_REQUEST only applies to permanent sessions, and
    # Superset never marks them permanent.
    from flask import session

    @app.before_request
    def _sliding_session():
        if "_user_id" in session:
            session.permanent = True


WTF_CSRF_ENABLED = True

ENABLE_PROXY_FIX = True
PROXY_FIX_NUM_PROXIES = 1

# ============================================================
# AUTH CONFIG
# ============================================================

AUTH_TYPE = AUTH_OAUTH
AUTH_USER_REGISTRATION = True

# Added to EVERY user at every login, on top of the mapped roles. Keep the
# Public role WITHOUT permissions: whatever it gets, every user gets. What a
# user can do comes from the functional DSP_* roles in the "roles" claim
# (DSP_DATA_*, DSP_APPLICATION_ADMIN, ...); a user without one can't open
# anything. Don't use Public as the embedded guest role either
# (GUEST_ROLE_NAME, see oidc/README.md step 8).
#
# Role naming:
#   DSP_* (not DSP_RLS_*)          functional, has permissions
#   DSP_RLS_<dimension>_<value>    data scope, NO permissions, selects RLS
#                                  (DSP_RLS_TYPE_KHCN, DSP_RLS_AREA_K11,
#                                  DSP_RLS_ORG_TSC / DSP_RLS_ORG_BRANCH)
#   <brcd> - <deptcd> - <deptnm>   department, NO permissions, dashboard grants
AUTH_USER_REGISTRATION_ROLE = "Public"
AUTH_ROLES_SYNC_AT_LOGIN = True        # roles are recomputed from the claims at every login

# Keys are values of the "roles" claim.
AUTH_ROLES_MAPPING = {
    "DSP_PLATFORM_ADMIN": ["Admin"],
    "DSP_APPLICATION_ADMIN": ["DSP_APPLICATION_ADMIN"],
    "DSP_DATA_STEWARD": ["DSP_DATA_STEWARD"],
    "DSP_DATA_ANALYST": ["DSP_DATA_ANALYST"],
    "DSP_DATA_APPROVE": ["DSP_DATA_APPROVE"],
    "DSP_DATA_VIEWER": ["DSP_DATA_VIEWER"],
    # Customer-type RLS: the IdP sends these in "roles" too. Their filters
    # (column IN (codes)) are created in Superset by setup_rls.py.
    "DSP_RLS_TYPE_KHCN": ["DSP_RLS_TYPE_KHCN"],
    "DSP_RLS_TYPE_KHDN": ["DSP_RLS_TYPE_KHDN"],
    "DSP_RLS_TYPE_ALL": ["DSP_RLS_TYPE_ALL"],
}

logger.info("AUTH_ROLES_MAPPING=%s", AUTH_ROLES_MAPPING)

# ============================================================
# OIDC PROVIDER
# ============================================================

OAUTH_PROVIDERS = [
    {
        "name": "iam-mis",
        "token_key": "access_token",
        "icon": "fa-circle-o",
        "remote_app": {
            "client_id": "superset",
            "client_secret": CLIENT_SECRET,

            "api_base_url": "https://iam-be.example.com",

            "access_token_url":
                "https://iam-be.example.com/api/v1/oidc/token",

            "authorize_url":
                "https://iam-fe.example.com",

            "userinfo_endpoint":
                "https://iam-be.example.com/api/v1/oidc/userinfo",

            "jwks_uri":
                "https://iam-be.example.com/api/v1/oidc/jwks",

            "client_kwargs": {
                "scope": "openid profile email",
                "verify": False
            },
        },
    }
]

# ============================================================
# DATA ACCESS MODEL
# ============================================================
# Superset users have no custom fields: FAB keeps only username, names,
# email and the roles computed from "role_keys" -- anything else returned
# by oauth_user_info (e.g. an "extra" dict) is dropped. So every attribute
# that drives access is carried by a role:
#
#   claim                  role                                 used for
#   roles                  functional DSP_* (AUTH_ROLES_MAPPING) what the user can do
#   brcd + deptcd + deptnm "<brcd> - <deptcd> - <deptnm>"       dashboards (DASHBOARD_RBAC),
#                                                               branch RLS
#   areacd                 DSP_RLS_AREA_<areacd>                area RLS
#   roles: DSP_RLS_TYPE_*  DSP_RLS_TYPE_KHCN / KHDN / ALL       customer-type RLS
#   brcd < 1080            DSP_RLS_ORG_TSC (head office),       head office vs branch
#   brcd >= 1080           DSP_RLS_ORG_BRANCH                   (RLS / dashboard grants)
#
# Department roles are normally created by the dept-role-sync job (so
# dashboards can be granted before anyone logs in). If a user's department
# role does not exist yet, it is created at login from the claims; the sync
# job later finds it by its "<brcd> - <deptcd> - " prefix. DSP_RLS_AREA_* and
# DSP_RLS_ORG_* roles are created at login: they hold no permissions, they
# only carry the code.
#
# NOTE: no double curly braces anywhere in this file -- if it is placed in
# the Helm chart's configOverrides, Helm renders it with tpl first.

DEPT_ROLE_CREATE_AT_LOGIN = True
AREA_ROLE_PREFIX = "DSP_RLS_AREA_"
# Head office vs branch, from the numeric brcd: below TSC_BRCD_BELOW -> TSC.
ORG_ROLE_PREFIX = "DSP_RLS_ORG_"
TSC_BRCD_BELOW = 1080
ORG_TSC, ORG_BRANCH = "TSC", "BRANCH"
ROLE_NAME_MAX = 64  # ab_role.name is varchar(64); same truncation as dept-role-sync

_DEPT_ROLE = re.compile(r"^([A-Za-z0-9]+) - ([A-Za-z0-9]+) - ")
_SQL_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9_]+$")


def _claim(me, name):
    value = me.get(name)
    return "" if value is None else str(value).strip()


def _user_role_names():
    user = getattr(g, "user", None)
    return sorted(r.name for r in (getattr(user, "roles", None) or []))


def _dept_codes():
    """[(brcd, deptcd)] from the user's department role(s)."""
    return [m.groups() for m in map(_DEPT_ROLE.match, _user_role_names()) if m]


def _prefixed(prefix):
    return [n[len(prefix):] for n in _user_role_names() if n.startswith(prefix)]


def _in_predicate(column, values):
    """column IN ('v1', 'v2'); 1 = 0 (no rows) when the user has no value."""
    if not _SQL_IDENTIFIER.match(column):
        raise ValueError(f"invalid column name: {column!r}")
    values = sorted({v for v in values if _SAFE_VALUE.match(v)})
    if not values:
        return "1 = 0"
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


# --- Jinja macros: use in RLS filter clauses and in virtual dataset SQL ---

def user_brcd_filter(column="brcd"):
    """RLS: brcd IN ('1050') from the user's department role."""
    return _in_predicate(column, [b for b, _ in _dept_codes()])


def user_area_filter(column="areacd"):
    """RLS: areacd IN ('K11') from the user's DSP_RLS_AREA_* role."""
    return _in_predicate(column, _prefixed(AREA_ROLE_PREFIX))


def user_role_filter(column, role_prefix):
    """RLS: column IN (<suffixes of the user's roles starting with role_prefix>)."""
    return _in_predicate(column, _prefixed(role_prefix))


def current_brcd():
    codes = _dept_codes()
    return codes[0][0] if codes else None


def current_dep():
    codes = _dept_codes()
    return codes[0][1] if codes else None


def current_regions():
    return _prefixed(AREA_ROLE_PREFIX)


JINJA_CONTEXT_ADDONS = {
    **globals().get("JINJA_CONTEXT_ADDONS", {}),
    "user_brcd_filter": user_brcd_filter,
    "user_area_filter": user_area_filter,
    "user_role_filter": user_role_filter,
    "current_brcd": current_brcd,
    "current_dep": current_dep,
    "current_regions": current_regions,
}

FEATURE_FLAGS = {
    **globals().get("FEATURE_FLAGS", {}),
    "DASHBOARD_RBAC": True,              # dashboards granted per department role
    "ENABLE_TEMPLATE_PROCESSING": True,  # renders the macros above
    "EMBEDDED_SUPERSET": True,           # dashboards are embedded
}

# ============================================================
# CUSTOM SECURITY MANAGER
# ============================================================

class CustomSecurityManager(SupersetSecurityManager):

    def oauth_user_info(self, provider, response=None):

        if provider != "iam-mis":
            return {}

        remote = self.appbuilder.sm.oauth_remotes[provider]

        me = remote.get("api/v1/oidc/userinfo").json()

        logger.info("OIDC userinfo: %s", me)

        parts = _claim(me, "fullName").split()
        brcd = _claim(me, "brcd")          # int in the claim (1050) -> "1050"
        deptcd = _claim(me, "deptcd")
        areacd = _claim(me, "areacd")

        role_keys = [str(r).strip() for r in (me.get("roles") or [])]
        if brcd and deptcd:
            role_keys.append(f"dept:{brcd} - {deptcd} - ")
            role_keys.append(f"deptnm:{_claim(me, 'deptnm')}")
        else:
            logger.warning("user %s has no brcd/deptcd claim: no department role", me.get("username"))
        if areacd:
            role_keys.append(f"area:{areacd}")
        if brcd.isdigit():
            role_keys.append("org:" + (ORG_TSC if int(brcd) < TSC_BRCD_BELOW else ORG_BRANCH))
        else:
            logger.warning("user %s has no numeric brcd claim (%r): no TSC/BRANCH role",
                           me.get("username"), brcd)

        user_info = {
            "username": me.get("username"),
            "first_name": parts[-1] if parts else "",
            "last_name": " ".join(parts[:-1]),
            "email": me.get("email"),

            # IMPORTANT: DSP_* / DSP_RLS_TYPE_* names + dept:/deptnm:/area:/org: keys
            "role_keys": role_keys,
        }

        logger.info("Mapped user_info: %s", user_info)

        return user_info

    def get_roles_from_keys(self, role_keys):
        # AUTH_ROLES_MAPPING for the "roles" claim values.
        roles = super().get_roles_from_keys(role_keys)
        deptnm = next((k[len("deptnm:"):] for k in role_keys if k.startswith("deptnm:")), "")
        for key in role_keys:
            role = None
            if key.startswith("dept:"):
                role = self._department_role(key[len("dept:"):], deptnm)
            elif key.startswith("area:"):
                code = key[len("area:"):]
                if _SAFE_VALUE.match(code):
                    role = self._find_or_create_role(AREA_ROLE_PREFIX + code)
                else:
                    logger.warning("ignoring area code %r (letters, digits, _ only)", code)
            elif key in ("org:" + ORG_TSC, "org:" + ORG_BRANCH):
                role = self._find_or_create_role(ORG_ROLE_PREFIX + key[len("org:"):])
            if role:
                roles.add(role)
        return roles

    def _department_role(self, prefix, deptnm):
        # Match by the stable "<brcd> - <deptcd> - " prefix: deptnm can be
        # renamed by dept-role-sync without breaking the link.
        matches = (
            self.session.query(self.role_model)
            .filter(self.role_model.name.startswith(prefix, autoescape=True))
            .all()
        )
        if len(matches) == 1:
            return matches[0]
        if matches:
            logger.warning("%r matches several roles %s, assigning none",
                           prefix, [r.name for r in matches])
            return None
        if not (DEPT_ROLE_CREATE_AT_LOGIN and deptnm):
            logger.warning("no department role %r* (run dept-role-sync)", prefix)
            return None
        return self._find_or_create_role((prefix + deptnm)[:ROLE_NAME_MAX])

    def _find_or_create_role(self, name):
        role = self.find_role(name)
        if role is None:
            logger.info("creating role %r at login", name)
            # add_role returns None if another login created it first
            role = self.add_role(name) or self.find_role(name)
        return role

    def get_rls_cache_key(self, datasource):
        # Superset keys cached chart data on the RLS clause *text* and the
        # dataset definition, which are the same for every user when they
        # call the macros above. The macros render from the user's roles, so
        # add those to the key -- otherwise one branch's/area's cached result
        # is served to another user.
        keys = super().get_rls_cache_key(datasource)
        braces = "{" + "{"
        if any(braces in k for k in keys) or braces in (getattr(datasource, "sql", None) or ""):
            keys.append("user_roles=" + "|".join(_user_role_names()))
        return keys


CUSTOM_SECURITY_MANAGER = CustomSecurityManager

DEBUG = True
LOG_LEVEL = "DEBUG"
