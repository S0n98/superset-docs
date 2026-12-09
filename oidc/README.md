# Manual setup: Superset with an OIDC IdP, department dashboards and RLS

This guide walks through setting up the access model on a Superset 6.0 that
logs in through an OIDC identity provider, step by step and by hand (in the
Superset UI where possible). The config is
[`superset_config.py`](superset_config.py) in this folder.

What you end up with:

| Who | Gets | From |
|---|---|---|
| Every user | `Public` (no permissions) | `AUTH_USER_REGISTRATION_ROLE` |
| Users with functional `DSP_*` roles in the `roles` claim | What they can do (view, create, admin) | `AUTH_ROLES_MAPPING` |
| Users with `brcd` + `deptcd` claims | Department role `<brcd> - <deptcd> - <deptnm>` -> the dashboards granted to it, and their branch's rows | Prefix lookup at login |
| Users with an `areacd` claim | `DSP_RLS_AREA_<areacd>` -> their area's rows | Created at login |
| Users with a numeric `brcd` claim | `DSP_RLS_ORG_TSC` if `brcd < 1080` (head office), else `DSP_RLS_ORG_BRANCH` | Created at login |
| Users with `DSP_RLS_TYPE_*` in the `roles` claim | Customer-type rows (`KHCN`, `KHDN`, or both) | `AUTH_ROLES_MAPPING` |

**Role naming.** Three kinds of roles, told apart by name:

| Kind | Name | Permissions | Purpose |
|---|---|---|---|
| Functional | `DSP_*` except `DSP_RLS_*` (`DSP_DATA_VIEWER`, `DSP_APPLICATION_ADMIN`, ...) | Yes | What the user can do |
| Data scope | `DSP_RLS_<dimension>_<value>` (`DSP_RLS_TYPE_KHCN`, `DSP_RLS_AREA_K11`, `DSP_RLS_ORG_TSC`) | **None** | Select RLS filters (or dashboard grants, for `DSP_RLS_ORG_*`) |
| Department | `<brcd> - <deptcd> - <deptnm>` | **None** | Dashboard grants, branch RLS |

Never give a `DSP_RLS_*` or department role permissions, and never
grant a dashboard to a `DSP_*` role (functional or data).

The IdP's userinfo must look like this (the shape the config was tested
with):

```python
{'username': 'sondanghoang', 'email': '...', 'fullName': 'Đặng Hoàng Sơn',
 'brcd': 1050, 'deptcd': '14', 'deptnm': 'Trung tâm tài trợ thương mại',
 'areacd': 'K11', 'area': 'Khối văn phòng',
 'roles': ['DSP_DATA_VIEWER', 'DSP_RLS_TYPE_KHCN']}
```

Steps:

1. [Configure Superset](#step-1--configure-superset)
2. [Create the functional roles (`DSP_*`)](#step-2--create-the-functional-roles-dsp_)
3. [Create the customer-type roles (`DSP_RLS_TYPE_*`)](#step-3--create-the-customer-type-roles-dsp_rls_type_)
4. [Create the department roles](#step-4--create-the-department-roles)
5. [First login: check a user's roles](#step-5--first-login-check-a-users-roles)
6. [Create the Row Level Security filters](#step-6--create-the-row-level-security-filters)
7. [Grant dashboards to departments](#step-7--grant-dashboards-to-departments)
8. [Embedded dashboards (optional)](#step-8--embedded-dashboards-optional)
9. [Verify](#step-9--verify)

---

## Step 1 — Configure Superset

**1.1 Put the config in place.** Copy [`superset_config.py`](superset_config.py)
into your deployment and replace the placeholder hostnames
(`iam-be.example.com`, `iam-fe.example.com`) with your IdP's.

- In the Helm chart, it goes under `configOverrides` (indent it under the
  key). The chart renders that text with Helm's `tpl` first, so it must not
  contain double curly braces, not even in comments. The file has none;
  keep it that way when you edit it.
- `CLIENT_SECRET` comes from the Vault file `/vault/secrets/superset`
  (`CLIENT_SECRET====<value>`), as before.

**1.2 Settings that matter** (already in the file):

| Setting | Value | Why |
|---|---|---|
| `AUTH_TYPE` | `AUTH_OAUTH` | Login through the IdP |
| `AUTH_USER_REGISTRATION_ROLE` | `"Public"` | Added to every user at every login. **Keep the `Public` role empty** (step 2.3) |
| `AUTH_ROLES_SYNC_AT_LOGIN` | `True` | Roles are recomputed from the claims at every login; roles added by hand in Superset are removed |
| `AUTH_ROLES_MAPPING` | functional `DSP_*`, `DSP_RLS_TYPE_*` | `roles` claim value -> Superset role |
| `FEATURE_FLAGS` | `DASHBOARD_RBAC`, `ENABLE_TEMPLATE_PROCESSING`, `EMBEDDED_SUPERSET` | Dashboard grants by role; Jinja in RLS clauses; embedding |
| `JINJA_CONTEXT_ADDONS` | `user_brcd_filter`, `user_area_filter`, `user_role_filter`, `current_brcd`, `current_dep`, `current_regions` | Macros used in RLS clauses (step 6) and dataset SQL |
| `CUSTOM_SECURITY_MANAGER` | `CustomSecurityManager` | Maps the claims to roles; fixes the chart cache key per user |

If your deployment sets `FEATURE_FLAGS` somewhere after this file, merge the
three flags into it there, or they are overwritten.

**1.3 Deploy** (e.g. `helm upgrade ... -f <values>`), then check the web pod
started and logged the mapping:

```bash
kubectl logs -n <ns> deploy/superset | grep AUTH_ROLES_MAPPING
```

The image needs `Authlib` (any OIDC Superset already has it).

---

## Step 2 — Create the functional roles (`DSP_*`)

A role named in `AUTH_ROLES_MAPPING` must exist in Superset, or it is
silently skipped at login.

**2.1 Import the exported roles** (one time, from a Superset pod):

```bash
kubectl cp data-access/roles/dsp_roles.json <ns>/<superset-pod>:/tmp/dsp_roles.json -c superset
kubectl exec -n <ns> <superset-pod> -c superset -- superset fab import-roles --path /tmp/dsp_roles.json
```

This creates `DSP_APPLICATION_ADMIN`, `DSP_DATA_STEWARD`,
`DSP_DATA_ANALYST` and `DSP_DATA_VIEWER` with their permissions (ACCESS-RULES
R7).

**2.2 `DSP_DATA_APPROVE` is not in the export.** If you map it, create it in
*Settings → List Roles → +* and give it the permissions it needs (or copy
another role's).

**2.3 Check `Public` has no permissions.** *Settings → List Roles → Public*:
the permission list must be empty. Every user has `Public`, so any permission
on it is given to everyone, including dataset access that would open every
dashboard without roles (step 7.3). Also make sure `PUBLIC_ROLE_LIKE` is not
set in the config.

A user whose `roles` claim has no functional `DSP_*` role (`DSP_RLS_*`
roles don't count) ends up with only `Public`
(plus department and area roles) and can't open any dashboard. That is
intended: every real user needs at least `DSP_DATA_VIEWER` from the IdP.

---

## Step 3 — Create the customer-type roles (`DSP_RLS_TYPE_*`)

*Settings → List Roles → +*, three times, **no permissions**:

- `DSP_RLS_TYPE_KHCN`
- `DSP_RLS_TYPE_KHDN`
- `DSP_RLS_TYPE_ALL`

They only select RLS filters (step 6.3). The IdP must send them in the
`roles` claim, with exactly these names.

If the IdP or Superset still uses older names (`RLS_TYPE_*`, `AREA_*`),
rename the roles in place in Superset (*edit* the role, change the name)
and change the IdP at the same time. Old `AREA_*` roles are not reused:
users get `DSP_RLS_AREA_*` at their next login, after which the old ones
can be deleted. Because roles are re-synced at every login, a `DSP_RLS_TYPE_*`
role added to a user by hand in Superset is removed at their next login.

---

## Step 4 — Create the department roles

Dashboards are granted to department roles, so they must exist before you
can grant anything. Role name format: `<brcd> - <deptcd> - <deptnm>`, e.g.
`1050 - 14 - Trung tâm tài trợ thương mại` (max 64 characters).

**Option A — the sync job (recommended):** creates every department from
the department API every 15 minutes and renames roles in place when
`deptnm` changes. See [`dept-role-sync/README.md`](../dept-role-sync/README.md).

1. Create a local Superset account for the job (SSO users have no password
   for the API):
   ```bash
   kubectl exec -n <ns> <superset-pod> -c superset -- superset fab create-admin \
     --username dept-role-sync --firstname Dept --lastname Sync \
     --email dept-role-sync@example.invalid --password '<strong password>'
   ```
2. Install the chart with `superset.authProvider: db`:
   ```yaml
   deptApi:
     url: https://<iam-be-host>/api/v1/departments/all   # job adds pageIndex/pageSize
     excludeBrcd: ["1000"]      # branches that get no roles
     authHeader: x-api-key
     authScheme: ""             # send the key as-is
   superset:
     url: http://superset.<ns>.svc.cluster.local:8088
     authProvider: db
   credentials:                 # or existingSecret / vault (see the chart)
     deptApiToken: "<x-api-key value>"
     supersetUsername: dept-role-sync
     supersetPassword: "<strong password>"
   ```
   ```bash
   helm upgrade --install dept-role-sync dept-role-sync/chart/dept-role-sync -n <ns> -f my-values.yaml
   # first run: add --set dryRun=true to the upgrade above, check that
   # "fetched N" matches the API's totalItems, then upgrade without it
   kubectl create job dept-role-sync-now -n <ns> --from=cronjob/dept-role-sync
   kubectl logs -n <ns> job/dept-role-sync-now
   ```

**Option B — by hand:** *Settings → List Roles → +*, name exactly
`<brcd> - <deptcd> - <deptnm>`, no permissions.

Either way, if a user logs in and their department role doesn't exist yet,
the config creates it from the `brcd`, `deptcd`, `deptnm` claims. The sync
job later finds it by its `<brcd> - <deptcd> - ` prefix.

**The codes must match.** The role is found by `"<brcd> - <deptcd> - "`
built from the claims (`brcd` 1050 -> `"1050"`). If the department API
writes codes differently (`"01050"`, `"014"`), users won't match their role.

---

## Step 5 — First login: check a user's roles

1. Log in through the IdP as a normal user.
2. As an admin, open *Settings → List Users* and find the user. Expected
   for the example claims (with `roles: ['DSP_DATA_VIEWER', 'DSP_RLS_TYPE_KHCN']`):

   | Role | From |
   |---|---|
   | `DSP_DATA_VIEWER` | `roles` claim |
   | `DSP_RLS_TYPE_KHCN` | `roles` claim |
   | `Public` | registration role |
   | `1050 - 14 - Trung tâm tài trợ thương mại` | `brcd` + `deptcd` |
   | `DSP_RLS_AREA_K11` | `areacd` |
   | `DSP_RLS_ORG_TSC` | `brcd` 1050 < 1080 |

3. If something is missing, the web pod log shows what the IdP sent and what
   was mapped:
   ```bash
   kubectl logs -n <ns> deploy/superset | grep -E "OIDC userinfo|Mapped user_info|department role|creating role"
   ```

Roles change only at login: after changing claims in the IdP, the user must
log out and in again.

---

## Step 6 — Create the Row Level Security filters

*Settings → Row Level Security → +* for each filter below. Field meanings:

- **Filter Type** — *Regular*: applies to users who have one of the
  **Roles**. *Base*: applies to everyone **except** the **Roles**.
- **Group Key** — filters with the same group key are ORed; different
  group keys are ANDed.
- **Datasets** — the filter applies only to the datasets you list. **Every
  new dataset must be added to the right filters**, or it isn't filtered.
- **Clause** — SQL added to the `WHERE`. The macros render per user from
  their roles; a user without the value gets `1 = 0` (no rows).

Replace the column names (`areacd`, `brcd`, `CUSTTPCD`) with your real
ones, and the code lists with yours.

**6.1 Area**

| Field | Value |
|---|---|
| Name | `RLS area: per user` |
| Filter Type | Base |
| Datasets | every dataset with an area column |
| Roles (excluded) | `Admin`, `DSP_APPLICATION_ADMIN` |
| Group Key | `area` |
| Clause | `{{ user_area_filter('areacd') }}` → `areacd IN ('K11')` |

**6.2 Branch** (datasets with no area column)

| Field | Value |
|---|---|
| Name | `RLS brcd: per user` |
| Filter Type | Base |
| Datasets | datasets with a `brcd` column but **no** area column |
| Roles (excluded) | `Admin`, `DSP_APPLICATION_ADMIN` |
| Group Key | `brcd` |
| Clause | `{{ user_brcd_filter('brcd') }}` → `brcd IN ('1050')` |

A dataset with an area column only gets the area filter, because the area
already covers the user's branch. If a dataset must be cut to the branch
even though it has an area column, add it to 6.2 as well.

**6.3 Customer type** — four filters, all with Group Key `custtpcd` and the
same datasets (every dataset with the type column):

| Name | Filter Type | Roles | Clause |
|---|---|---|---|
| `RLS type = KHCN` | Regular | `DSP_RLS_TYPE_KHCN` | `CUSTTPCD IN (4, 5, 6)` |
| `RLS type = KHDN` | Regular | `DSP_RLS_TYPE_KHDN` | `CUSTTPCD IN (1, 2, 3)` |
| `RLS type = ALL` | Regular | `DSP_RLS_TYPE_ALL` | `CUSTTPCD IN (1, 2, 3, 4, 5, 6)` |
| `RLS type: deny by default` | Base | `Admin`, `DSP_APPLICATION_ADMIN` (excluded) | `1 = 0` |

A KHCN user gets `(1 = 0 OR CUSTTPCD IN (4, 5, 6))`; a user with no
`DSP_RLS_TYPE_*` role gets `1 = 0`. `ALL` is the union of the lists, so a code
in neither list stays hidden. If the column is text, quote the codes:
`CUSTTPCD IN ('4', '5', '6')`.

Instead of clicking, [`data-access/setup_rls.py`](../data-access/setup_rls.py)
creates the same filters from `rls_config.json`
(`"values": {"KHCN": [4, 5, 6], "KHDN": [1, 2, 3]}, "all_values": ["ALL"]`).

**6.4 Who is not filtered:** `Admin` and `DSP_APPLICATION_ADMIN` are
excluded from every Base filter, so they see all rows. RLS does not apply
in SQL Lab; only those two roles have SQL Lab.

---

## Step 7 — Grant dashboards to departments

1. Open the dashboard → *… → Edit properties*.
2. **Roles:** add the department role(s) that should see it, e.g.
   `1050 - 14 - Trung tâm tài trợ thương mại`.
   - **Only department roles**, or `DSP_RLS_ORG_TSC` / `DSP_RLS_ORG_BRANCH`
     to open a dashboard to all of head office / all branches. Never other
     `DSP_*` roles, `Public`, `DSP_RLS_AREA_*` or `DSP_RLS_TYPE_*`.
     Everyone has `Public`, and a dashboard granted to a role everyone has
     is open to everyone.
   - The ORG roles can also drive RLS if a dataset has a matching column:
     `{{ user_role_filter('<column>', 'DSP_RLS_ORG_') }}` renders
     `<column> IN ('TSC')` or `<column> IN ('BRANCH')`.
3. **Owners:** owners always see the dashboard. Don't add viewers as owners.
4. Save, then **Publish** it (toggle *Draft* → *Published*). A draft is
   visible only to Admins and owners.
5. **Every published dashboard must have at least one role.** A published
   dashboard with no roles is visible to anyone who can read its datasets
   (Admin, `DSP_APPLICATION_ADMIN`, and anyone a role gives dataset access).

Users see the dashboard's data without any dataset permission, only inside
that dashboard, with the RLS filters of step 6 applied.

---

## Step 8 — Embedded dashboards (optional)

Embedded viewers are **guest users**, not Superset users: they have no
department, area or type role, and dashboard roles (step 7) don't apply to
them. The host application decides who sees what by the guest token it
requests.

**8.1 Use a dedicated guest role**, not `Public`. Every logged-in user
has `Public`, so permissions given to it for guests would reach everyone.
Add to the config:

```python
GUEST_ROLE_NAME = "EMBED_GUEST"
GUEST_TOKEN_JWT_SECRET = os.environ["GUEST_TOKEN_JWT_SECRET"]   # from Vault, never the default
```

Create the role `EMBED_GUEST` (*Settings → List Roles*) with the permissions
needed to view a dashboard; start from `DSP_DATA_VIEWER`'s permissions.
Guests get the embedded dashboard's datasets through the token, not through
the role.

**8.2 Enable embedding on the dashboard:** *… → Embed dashboard* → set
**Allowed domains** to the host application's origin (empty = any site),
then copy the embed UUID.

**8.3 Row filtering for guests.** The Base filters of step 6 also apply to
guests (unless excluded), and the macros render `1 = 0` for them (no
roles), so an embedded dashboard shows **no rows** by default. To show
data:

1. Add `EMBED_GUEST` to the excluded roles of the Base filters (6.1, 6.2,
   6.3 deny).
2. Have the host application put the user's filters in the token:

```bash
POST /api/v1/security/guest_token/     # as the host app's service account
{
  "user": {"username": "sondanghoang"},
  "resources": [{"type": "dashboard", "id": "<embed uuid>"}],
  "rls": [
    {"clause": "areacd = 'K11'"},
    {"clause": "CUSTTPCD IN (4, 5, 6)"}
  ]
}
```

After step 1, an embedded viewer sees only what the token's `rls` allows.
If the host app sends no `rls`, they see every row.

**8.4 The service account** that requests tokens needs
`can_grant_guest_token`. Give it only to that account (no `DSP_*` role has
it). Anyone with it can open any dashboard through the embedded page.

Embedding does not open the dashboard to other users in Superset's own UI;
there, step 7 decides.

---

## Step 9 — Verify

For each test user (log in as them, or check as an admin):

| Check | How | Expected |
|---|---|---|
| Roles | *Settings → List Users* | As in step 5 |
| Dashboards | *Dashboards* list | Only dashboards granted to their department |
| Other departments' dashboards | Open by URL | "Access denied" / not found |
| Rows | Open a chart → *… → View query* | `WHERE` contains `areacd IN ('K11')`, `CUSTTPCD IN (...)`, or `brcd IN ('1050')` |
| User without area / type | Same | `1 = 0` → no rows |
| Admin | Same chart | No RLS clause, all rows |

To find out why a user sees a dashboard, run (inside a Superset pod):

```bash
kubectl cp tools/explain_dashboard_access.py <ns>/<superset-pod>:/tmp/x.py -c superset
kubectl exec -n <ns> <superset-pod> -c superset -- sh -c 'cd /app && python /tmp/x.py <username> <dashboard_id>'
```

It prints the user's roles and data permissions, the dashboard's roles,
owners and published state, and the rule that lets the user in.

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| User has no department role | `brcd` or `deptcd` claim missing, or the codes differ from the department API (step 4). Check `Mapped user_info` in the log |
| `... matches several roles ..., assigning none` in the log | Two roles start with the same `<brcd> - <deptcd> - `. Delete the wrong one |
| A role I added by hand disappeared | `AUTH_ROLES_SYNC_AT_LOGIN` rebuilds roles from the claims at every login. Add it in the IdP |
| Viewer sees a dashboard of another department | The dashboard is granted to `Public`/`DSP_*`, has no roles, or the viewer is an owner, or `Public` has permissions. Run `explain_dashboard_access.py` |
| Charts show no rows | The user has no area/type role, so a deny filter applies. Check *View query* for `1 = 0` |
| Chart shows `{{ ... }}` or a Jinja error | `ENABLE_TEMPLATE_PROCESSING` is not on, or `FEATURE_FLAGS` is overwritten later in the config |
| `function "..." not defined` from Helm | Double curly braces somewhere in `configOverrides` (often a comment) |
| One user briefly sees another branch's numbers | The `get_rls_cache_key` override in the config was removed. Keep it |
| Embedded dashboard shows no rows | Guest role not excluded from the Base filters, or the token has no `rls` (step 8.3) |

---

## Tested

On Superset 6.0 (2026-12-09), the config logged users in through its own
`oauth_user_info` with a fake IdP returning the claim shape above: 22/22
checks.

- roles for the example user;
- matching an existing department role by prefix, and creating a missing one;
- re-login without duplicate roles;
- a user with no functional `DSP_*` role can't read dashboards;
- missing claims and unsafe area codes;
- `DSP_RLS_ORG_TSC`/`BRANCH` at the 1079/1080 boundary, none for a
  non-numeric `brcd`, and switching when a user's `brcd` changes;
- rendered macros;
- per-user cache keys.

The UI steps (6, 7, 9) are the same as in the LDAP setup, where the
end-to-end test passes 100/100
([`data-access/demo/test_access.py`](../data-access/demo/test_access.py)).
Step 8 (embedding) follows Superset 6.0's source but was not run
end-to-end.
