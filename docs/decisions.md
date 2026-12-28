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
20,000 deletes) ([pricing](https://cloud.google.com/firestore/pricing)). Not measured. A database exists since 2026-12-24.

### Default service account
Turning on Compute Engine creates a default service account with the Editor role, and a job deployed without an
identity runs as it. Decision: every job names its own identity, and candidate code never runs under the default one.

## Running candidate code on Cloud Run, checked 2026-12-24

Checked with two short jobs in us-central1, one probe each, using public Python images. One run of each, so these show
what can work, not how reliably.

### bwrap: works in a job
bwrap started with all namespaces, network included, as root and as an unprivileged user. So did `unshare -n` and
`unshare -rn`. Only a trivial command was run inside it, not the verdict code.

### Cloud Run sandbox with its own image: holds
The feature is pre-release (beta job setting). The sandbox was started from a template image, inside the job.
- A file planted in the job's container, another lane's folder and the job's environment were not visible.
- No network: name lookup, a public address and the metadata server all failed.
- A shared in-memory folder passed input in and output back; input and output also worked over stdin and stdout.
- A server and its client inside one sandbox could talk over loopback.
- Starting a one-shot sandbox took about 0.2 s.
- `ulimit` held for memory and process count.
- Without limits, a memory hog and a fork bomb each killed their own sandbox; the job went on and started the next one.
  The sandbox shares the job's memory, so a missing report must count as invalid, never as a pass.
- Giving up on a call leaves a detached sandbox running; it has to be deleted by force.

Without a template the sandbox could read the job container's files, the planted one included. Never run candidate code
that way.

Decision (2026-12-24): bwrap carries the first cloud verdict; the Cloud Run sandbox comes later.
- Why bwrap first: it is the runner that exists and is tested, it was seen to start inside a job, and it depends on no
  pre-release feature. It is the shortest way to a verified verdict.
- What that accepts: candidate code still shares its sandbox with the hidden check, as it does locally; nothing limits
  its memory or process count; its dependencies are built into the job's image, one image per set.
- Why the sandbox later: an image per task, the job's files out of reach and a memory hog contained, for the price of a
  new runner and a beta job setting.

## First verdict on Cloud Run, 2026-12-24

One run of the example pack (`examples/llm-chat-blocking`) as a Cloud Run job in us-central1. One run, one pack: it
shows the path works end to end, not how often it passes.

### What ran
- Terraform (`infra/`) and an image built with Cloud Build: one job, 1 task, no retry, 2 CPU, 4 GiB.
- The job's identity may keep run records and read one secret, the model key. The key's value is added by hand, so it
  is not in the repository or the Terraform state.
- Before any paid call: the sandbox self-check, then a grading rehearsal of a comment-only change with no model call.
  Both ran as expected inside the job: the rehearsal's verdict was `fail` for no gain, and its patch was kept.
- Researchers on `deepseek/deepseek-v4.1-flash-1214` through OpenRouter, capped at 0.10 and 0.40 USD per million
  input and output tokens. The director calls no model.

### Result
- `passed`: p95 latency 356 ms before, 56 ms after (gain 0.84; 0.10 was needed). The patch keeps the flush to disk.
- 3 minutes 47 seconds, 16 model calls, 0.023 USD of model spend counted at the price ceiling. Compute cost was not
  measured.
- Nothing shown to a researcher held the hidden check's own code. Checked by searching their records for its
  distinctive lines.

### What it showed that needs work
- One of the two researchers submitted an empty patch: its replies were cut at the 4,000 output-token limit.
- The graded patch also holds the other researcher's scratch benchmark and its output files.
- Neither researcher used the capped dev check.
- What stays on the job's disk is lost when the job ends, tool results over 8 KiB among them. The verdict, the event
  log and the graded patch are in Firestore.

### Decisions
- Job timeout 65 minutes: the example pack allows itself 60, and a job killed first leaves the run with no verdict.
- The whole run stays in one job. Splitting the director and the researchers is not needed for this.
- Until the Cloud Run sandbox replaces bwrap, only bwrap keeps candidate code from the job's identity. That is
  accepted until then. The decision above, a separate identity with no roles for candidate code, is not built yet.
- Next for the director: choose which researcher's patch goes to the hidden check.

## Second run on Cloud Run, 2026-12-24

The same pack and job, with an image that answers two problems of the first run. Still one pack, and two runs do not
say how often it passes.

### What changed
- Researchers may write 16,000 output tokens in a reply, up from 4,000.
- New files whose path starts with `scratch` are left out of a researcher's patch, and the researcher is told. A real
  new file named that way would be left out too.
- The sandbox self-check ran first and passed. The grading code had not changed, so there was no rehearsal.

### Result
- `passed`: p95 latency 356 ms before, 57 ms after (gain 0.84; 0.10 was needed). The patch changes only `app.py` and
  keeps the flush to disk.
- 4 minutes 53 seconds, 20 model calls, 0.029 USD of model spend counted at the price ceiling. Compute at list price
  for that time is about 0.013 USD, within the monthly free tier; the bill itself was not checked.
- Both researchers returned a patch. No reply was cut; two were over the old limit (5,577 and 7,458 tokens).
- Seven scratch files were left out of the two patches.
- The hidden check's distinctive lines are in none of the researchers' records. One long reply is held only as a file
  in the job and was not searched.

### What it showed that needs work
- Neither researcher used the capped dev check, and both used all 10 of their model calls.
- The graded patch was the request-path researcher's only because that lane is listed first. The other patch was never
  graded, and only its hash is kept.

## Resume on one machine, 2026-12-25

A killed run can go on from its log, on the machine and in the folder it started in. Not on Cloud Run yet.

### Decisions
- One machine first. A lane's files stay on the local disk, and each finished tool call that can change them keeps a
  checkpoint.
  Resuming in a new Cloud Run job needs those files stored outside the job; that is decided later.
- Only one process may work on a run. It holds a lease of 60 seconds, renewed every 15, and every write to the log
  carries a fence number, so a process that lost the run cannot write to it.
- Resume refuses before it writes anything: no record of the run, another process holding it, changed code, a changed
  pack, or a lane's files that do not match the log.
- A finished call is read back from the log. The call in flight at the kill runs again, its earlier reserve stays
  counted as spent, and it uses up one more call of the cap.
- Time spent dead counts against the run's deadline.

### Tested
- The real program is killed during a model call, during a command, during the director's pick and during the final
  check, then resumed. The model provider is a stand-in and the log is the Firestore emulator. These tests skip on a
  machine without the emulator.
- Not tested: real Firestore, a real model, a power cut, other kill points.

### Known rough edge
- With the store unreachable, `resume` can take several minutes to give up, and prints nothing meanwhile.
- If the call in flight had already changed files, the lane's checkout is rebuilt from the last checkpoint. Files the
  repository's ignore rules cover are not in it.

## Grading apart from the patched code, 2026-12-25

### The gap
The final check ran in one sandbox with the patched code. In the injection test's own pack, a patch that reads the
check's answers scores 4 of 4 there; the unchanged code scores 1.

### Decisions
- A pack may name a `serve` command. The patched service and the check then run in two sandboxes inside a third, and
  talk over its loopback. The service gets the repo and no check, the check gets `hidden/` and no repo.
- The outer one is the sandbox that existed already, and one function builds all three, so there is one list of what a
  sandbox may see.
- The check, not the harness, waits for the service, and has to treat its answers as untrusted; the example's does.
  What the service prints is thrown away.
- Packs without `serve` keep the old way, and the verdict says which was used. There is no silent fallback: where
  bwrap cannot nest, a served pack ends in `error`, and the job's self-check fails before any model call.
- The example's benchmark no longer runs the repo's tests: the dev check runs them first, in a sandbox without the
  check.
- Not chosen: a relay between two separate networks (more parts), and the Cloud Run sandbox (pre-release, cloud only).

### Checked
- Locally: the same test patch gains nothing when graded apart.
- Locally, the example with a hand-written fix (a threaded server), three repeats, one run each way on one machine: p95 356 ms unchanged
  and 55 ms fixed when graded apart, 355 ms and 54 ms the old way.
- On Cloud Run, 2026-12-25: nesting only, and it holds. One execution of the job with the image it already had, no
  model call. A script started a bwrap sandbox in the job and two more inside it. The two shared a loopback, each
  saw its own folder and processes, and the one serving reached neither the internet nor the metadata address. The grading code
  and the new self-check had not run there yet.
- On Cloud Run, 2026-12-26: the self-check passed in one execution of the job with a new image, no model call. It
  probes the agents' sandbox, the grading cell and the keyrings. No patch has been graded apart in the job yet.

### Kernel keyring, closed afterwards, 2026-12-25
The sandboxes shared the host's kernel session keyring. On a developer machine, with a throwaway keyring, code in a
sandbox read a key, erased the keyring, and left a key that the next run read, in the shared sandbox and in the patched
service's. It was older than the change above.

- A seccomp filter, given to bwrap, refuses `add_key`, `request_key` and `keyctl`. A new session keyring was not
  enough: the user keyrings answer to ids of their own. Calls for another kind of machine, the 32-bit ones included,
  are refused too, and a machine whose call numbers are not listed gets no sandbox.
- The filter is inherited, so the one on the grading cell's outer sandbox also holds the service and the check.
- `/proc/keys` is covered in every sandbox that runs the agents' commands or patched code. The outer one of the cell is
  left as it was, or the two inside it could not mount a `/proc`. For the same reason a command in a sandbox can no
  longer start a sandbox of its own with a new `/proc`.
- The self-check now reports a sandbox that the kernel still answers, or that can open `/proc/keys`.
- Tested on one x86_64 machine. The self-check passed in a Cloud Run job on 2026-12-26. The aarch64 numbers have never run.
- Not covered: the minikube director's sandbox gets the filter but keeps `/proc/keys`, and has not been run with the
  real CLI.

### Also fixed, 2026-12-25
- The minikube director read the pack's own `task.json`, with the final command, the bar and `serve`, and its notes
  reach the researchers. It now gets the files the researchers get, and no other file of the pack folder.
- A very deep folder tree ended grading with no verdict: `shutil.rmtree` and `shutil.copytree` recurse. Copies are now
  deleted with `rm`, and a patch that nests more than 100 folders, or makes a folder path over 2048 bytes, fails.
- Output or a log line that is too deeply nested, or holds a number too long or too big to read, also ended grading
  with no verdict. It now counts as unreadable.

## The director writes the lane briefs, 2026-12-25

Off by default, turned on with `--director-briefs`.

- One recorded call before the first lane, given only the goal and the pack's lane names and briefs. Only the brief
  text changes; names, count and caps stay the pack's. The patch pick judges against the briefs the lanes got.
- Any failure keeps every pack brief, so a run is never stopped by it. It may not take model calls the lanes or the
  pick could need, nor more than a tenth of the money cap, and it waits at most a tenth of the time left.
- Open: no money is set aside for the lanes after it, the Cloud Run job passes no such flag, the public export still
  shows the pack's briefs, and no real model has seen the prompt.
- Tested with a fake model only.

## A second sandbox for candidate code, 2026-12-27

Until now candidate code was kept from the job's identity and model key by bwrap alone, in the same container. The
plan of 2026-12-22 was an identity with no roles; as found then, such an identity still gets a token. This replaces it
with no identity at all.

### Decisions
- A Cloud Run sandbox inside the same job, not a separate service without roles. It is a pre-release feature.
- All three paths go there: agents' commands, dev check, final check. Narrow to the first two if grading a served pack
  does not work inside it.
- The harness never runs as root.
- The sandbox does not limit memory, and we say so. Per-process limits are added.
- Claim only what an execution of the job showed.
- bwrap stays the default. There is no silent fallback from one sandbox to the other.

### What the trial showed, 2026-12-26
- Commands there run as root with almost no capabilities, whatever the image's user. They cannot switch user or pass
  over file permissions, so the runner opens up the folder before each command and a clean-up sandbox does after it.
- bwrap does not nest inside it. A served final check stays in bwrap in the job's container.
- A mount of a folder that does not exist hangs the call, so the runner checks first.
- Environment, files, metadata server, DNS and outside addresses were not reached. Per-process limits held.

### Shown in the job, 2026-12-27, no model call
- Self-check, execution lab-run-v48v6: passed, commands in the Cloud Run sandbox, served final check in bwrap.
- Rehearsal, execution lab-run-hjztk: three patches made by a script, graded through each sandbox. A comment failed,
  a hand-written fix passed (gain 0.84 both ways), and a patch that serves only if it can see the check failed. The
  served final check ran in bwrap both times, so the two differ in where the dev check ran.
- Not shown: a model or agent using the sandbox, a final check without `serve` inside it, and whether anything
  outlives a command in other ways than the self-check's probe.

### The paid run, 2026-12-27
One probe with no model call, then one paid run of the example pack. One run, one pack: it shows the path works, not
how often it passes.

- Probe, execution lab-run-fcjxh: a command in the sandbox saw neither the model key's variable name nor its value; a
  detached writer stopped when its command ended normally; the example with `serve` removed was graded inside the Cloud
  Run sandbox, where a comment failed and a hand-written fix passed (gain 0.83).
- Run, execution lab-run-h4qq8: `passed`, p95 356 ms before, 55 ms after (gain 0.85; 0.10 was needed). The researchers'
  13 commands ran in the Cloud Run sandbox. The served final check ran in bwrap, apart from the service.
- About 12 minutes, 21 model calls, 168,579 tokens, 0.080 USD of model spend counted at the price ceiling: 0.025 for the
  researchers, 0.056 for the director's pick. Compute cost was not measured.
- The director's pick, in its first paid run, chose one of two patches in 36 seconds without falling back.

### What it showed that needs work
- The graded patch writes its response headers by hand and drops `Server` and `Date` (read from the patch, not run).
  The goal says not to change what the service returns. The verdict passed: neither check looks for a missing header.
- The pick is shown each researcher's summary cut at 1,000 characters. One researcher reported that its own version
  failed with 32 clients at once, past the cut. The pick did see the patches. The graded patch was not checked by us at
  that load.
- Cloud Logging keeps each sandbox start in full, the wrapper's source and the model's command included.

Not decided: whether a final check should compare headers, and whether the pick should see whole summaries.
