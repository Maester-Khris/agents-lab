# Decisions

## Cloud assumptions, checked 2026-12-22

Checked with short Cloud Run jobs in one region (us-central1) and from Google's documentation.

### Blocked egress: works
A job whose traffic all goes through a private network with a deny-all egress rule, no NAT and no private Google
access could not reach the internet by name or address, nor the Google APIs. The same job without that network could.
Not tested: whether names can still be used to leak data through DNS lookups.

### Identity with no roles: still gets a token
The metadata server gave a job running as an identity with no project roles an access token (with broad scopes) and an
identity token, also with egress denied. With that access token, listing buckets, jobs, secrets and databases and
reading the project were all refused.
Decision: the sandbox that runs candidate code uses its own identity with no roles, and denied egress. The token
exists but can reach nothing from there; any role granted to that identity later is reachable by candidate code.

### Job timeout
A 30 second task timeout stopped a 300 second sleep. The limit can be set up to 604800 seconds (168 hours).

### Spend limits
Cloud Run has a real spend cap, not only budget alerts: one project and one service per cap. It acts on estimated
gross cost, not instantly, and any overage is billed
([spend caps](https://docs.cloud.google.com/billing/docs/how-to/budgets-spend-caps)). Actual costs usually appear
within a day and sometimes later. It does not cover Firestore or Secret Manager.
Decision: keep the spending gate in the code as the limit that acts before a call. The cap and the alerts are backstops.

### Idle cost of Firestore
Nothing at our size: one database per project has a free daily quota (1 GiB stored, 50,000 reads, 20,000 writes,
20,000 deletes) ([pricing](https://cloud.google.com/firestore/pricing)). Not measured: no database has been created.

### Default service account
Turning on Compute Engine creates a default service account with the Editor role, and a job deployed without an
identity runs as it. Decision: every job names its own identity, and candidate code never runs under the default one.
