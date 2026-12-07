"""Explain why a user can (or can't) see a dashboard in Superset.

Run inside a Superset pod/container (needs the app config + metadata DB):
    python explain_dashboard_access.py <username> <dashboard_id>

Prints the facts Superset's access check uses, then which rule lets the
user in. Read-only: changes nothing.
"""
import sys

from superset.app import create_app

app = create_app()

with app.app_context():

    from superset import db, is_feature_enabled, security_manager
    from superset.dashboards.filters import DashboardAccessFilter
    from superset.models.dashboard import Dashboard
    from flask_appbuilder.models.sqla.interface import SQLAInterface
    from superset.utils.core import override_user

    USERNAME, DASHBOARD_ID = sys.argv[1], int(sys.argv[2])
    DATA_PERMS = ("datasource_access", "schema_access", "catalog_access", "database_access",
                  "all_datasource_access", "all_database_access")

    try:
        from importlib.metadata import version
        print("Superset version   :", version("apache-superset"))
    except Exception:  # noqa: BLE001
        pass
    print("DASHBOARD_RBAC     :", is_feature_enabled("DASHBOARD_RBAC"))

    user = security_manager.find_user(username=USERNAME)
    dash = db.session.get(Dashboard, DASHBOARD_ID)
    assert user, f"no user {USERNAME!r}"
    assert dash, f"no dashboard {DASHBOARD_ID}"

    user_roles = {r.name for r in user.roles}
    dash_roles = {r.name for r in dash.roles}
    owners = [o.username for o in dash.owners]
    print(f"\nUser {USERNAME!r} roles     : {sorted(user_roles)}")
    print(f"Dashboard {DASHBOARD_ID} {dash.dashboard_title!r}")
    print("  published        :", dash.published)
    print("  roles            :", sorted(dash_roles) or "(none)")
    print("  owners           :", owners)
    print("  datasets         :", sorted(ds.perm for ds in dash.datasources) or "(none)")

    print("\nUser's data permissions (by role):")
    for role in user.roles:
        perms = sorted(f"{p.permission.name} on {p.view_menu.name}" for p in role.permissions
                       if p.permission and p.permission.name in DATA_PERMS)
        print(f"  {role.name}: {perms or 'none'}")

    with override_user(user):
        is_admin = security_manager.is_admin()
        is_owner = security_manager.is_owner(dash)
        ds_access = {ds.perm: security_manager.can_access_datasource(ds) for ds in dash.datasources}
        listed = DashboardAccessFilter("id", SQLAInterface(Dashboard)).apply(
            db.session.query(Dashboard.id), None).filter(Dashboard.id == DASHBOARD_ID).count() > 0
        try:
            security_manager.raise_for_access(dashboard=dash)
            opens = True
        except Exception:  # noqa: BLE001
            opens = False

    print("\nDataset access     :", ds_access or "(dashboard has no datasets)")
    print("Shown in list      :", listed)
    print("Opens by URL       :", opens)

    print("\nWhy:")
    rbac = is_feature_enabled("DASHBOARD_RBAC")
    reasons = []
    if is_admin:
        reasons.append("user is Admin -> sees every dashboard")
    if is_owner:
        reasons.append(f"user is an OWNER ({owners}) -> owners always see it, draft or not")
    if rbac and dash_roles:
        shared = user_roles & dash_roles
        if shared and dash.published:
            reasons.append(f"dashboard is granted to {sorted(shared)}, which the user has")
        elif shared:
            reasons.append(f"granted to {sorted(shared)} but it's a DRAFT -> not via roles")
    else:
        why = ("DASHBOARD_RBAC is OFF, so the Roles field is ignored" if not rbac
               else "dashboard has NO roles")
        if not dash.datasources:
            reasons.append(f"{why} and no datasets -> anyone can open it by URL "
                           "(even as a draft); the list hides it")
        elif any(ds_access.values()):
            readable = [k for k, v in ds_access.items() if v]
            if dash.published:
                reasons.append(f"{why} -> anyone who can read one of its datasets sees it; "
                               f"user can read {readable}")
            else:
                reasons.append(f"{why}, DRAFT -> not listed, but opens by URL for anyone who "
                               f"can read one of its datasets; user can read {readable}")
    if not reasons:
        reasons.append("no rule grants access" + ("" if not (listed or opens) else
                       " -- but Superset allows it: check the version/custom security manager"))
    for r in reasons:
        print("  -", r)
