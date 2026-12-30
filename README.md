# agents-lab

An application-agnostic harness for long-running research agents. Give it a repo and a goal. Agents work in a sandbox, in a local cluster (minikube) or in a Cloud Run job; a check they are not shown grades the result.

## How it works

A **task pack** (`task.json` in a folder) describes the job:

- the goal, and a repo: a path inside the pack folder (the minikube launcher also takes a URL and ref, which `run_local.py` and the Cloud Run job refuse)
- protected paths the agents may not change
- a visible dev check and a hidden final check (command, metric, direction, and optionally the service to start)
- one to four lanes, each with a brief, and caps on time, runner requests and model calls

The pack's `hidden/` folder is never mounted in the pod. The verdict runs on the host, from the saved patch, in a sandbox without network. The repo reaches the pod as a git bundle on a work branch with no remote, so nothing can be pushed. `SPEC.md` and `START.md`, the documents the agents read, are generated from the pack and never contain the final check's command.

A final check may name a service to start, in `serve`. It runs in the repo and has to stay in the foreground: its sandbox ends when the command does. The check's `command` starts at the same time and waits for the service itself. It finds no repo beside it, only the pack's `hidden/` folder, so a pack with `serve` needs one. What the service answers comes from patched code, so the check should not trust it.

## Threat model

Repo contents, model output and patches are not trusted. The aim is to protect the hidden check, the verdict, the model key and the host. The protection is partial: the known gaps are listed below.

- **While agents work** in a run of `lab/cloud/run_local.py`, locally or in the Cloud Run job, their commands run without the hidden check, without the host's environment and without network. A test plants instructions in a repo's README, has a scripted stand-in model follow them, and checks in the run log that it could not read the hidden check or a planted host secret, send anything out, or get a change to a protected test into its patch. The test does not show whether a real model would follow the instructions, and does not cover the minikube path. An agent's pod there has network access (the model gate, Redis, DNS, and a proxy to a short list of research hosts) and may hold an optional search key.
- **A second sandbox in the Cloud Run job.** When `sandbox_image` is set, the agents' commands and the dev check run in a Cloud Run sandbox started from an image of its own, which holds tools and nothing of the program or the pack. It has no identity, no network and none of the job's files, apart from the one checkout mounted for the call (and, for a final check, a read-only copy of the check). It is on the same instance as the model key, and Cloud Run sandboxes are a pre-release feature. Each process is limited; total memory is not. A final check without `serve` is sent there too, which has been tested locally with a stand-in only; a served one stays in bwrap in the job's container, because bwrap does not nest inside that sandbox. One paid run has used it, on 2026-12-27.
- **While a patch is graded**, a pack that names a `serve` command has the patched service in one sandbox and the hidden check in another. The service does not see the check's folder or processes, the check does not see the repo, they talk over a loopback address of their own, and what the service prints is thrown away. In the test above, the agent ends with a patch that tries to read the check's answers: it gains nothing, and the run ends `failed`.
- **The kernel's keyrings** are closed to the agents' commands and to patched code. bwrap does not wall them off, so a seccomp filter refuses `add_key`, `request_key` and `keyctl`, on every keyring, and `/proc/keys`, which lists keys without those calls, is covered. One side effect: a command in the sandbox can no longer start a sandbox of its own with a new `/proc`. Tested with throwaway keys on an x86_64 developer machine. The self-check, which touches no key, found both closed in a Cloud Run job on 2026-12-26. The aarch64 numbers have never run.
- **A self-check** probes the sandbox the run will use, and the grading ones, before a Cloud Run job calls a model, and the job starts no run if it reports a problem. With the second sandbox it passed in the job on 2026-12-27, including probes that a command cannot open the output its result is read from, and that a writer a command leaves behind, after killing the process that would end it, stops when the sandbox does. That day three patches made by a script got the same verdicts through both sandboxes, with no model call. One paid run has used the separate grading, on 2026-12-27.

What this does not stop:

- A pack without `serve` runs the patched code in one sandbox with the hidden check, which it can read and so pass without being better. A test shows this. The verdict records `"isolation": "shared"`.
- With the default sandbox, only bwrap separates candidate code from the job's identity and model key, which are in the same container. So it still does for the final check of a served pack, also when the job has the second sandbox. Google does not document bwrap as supported in a Cloud Run job.
- The sandbox of the minikube director's CLI gets the same keyring filter, but its `/proc/keys` is not covered, so that CLI can still read the names of keys on the host, though not what they hold. The filter has not been tried with the real CLI.
- The repo's own tests run patched code, so a hostile patch can fool them, including the example's flush and restart tests.
- The patched service sees every benchmark request and could treat them specially.
- bwrap limits neither memory nor process count. The Cloud Run sandbox limits each process, not the total.
- A patch that tries to cheat, fails, and is really faster still passes.

## Layout

- `examples/` example task packs (`llm-chat-blocking`: a small chat service with a hidden blocking path)
- `lab/host/` director, launcher (`launch.sh`) and run settings
- `lab/job/wrapper/` task pack loader, hook, preflight, report gate, spec generator
- `lab/job/pod/` rules and tools inside the pod
- `lab/job/k8s/` cluster manifests, namespaced from the pack
- `lab/cloud/` the director and the researchers, run in one process with `run_local.py` (needs `requirements.txt`): run record and event log (in memory or Firestore), caps and admission gate, MCP server for the researcher's tools, researcher, verifier (capped dev check, pass or fail final verdict), resume of a killed run, the runner for Cloud Run sandboxes, and the container images and sandbox self-check of the Cloud Run job
- `infra/` Terraform for the Cloud Run job, its identity, the run records and the model key's secret
- `frontend/` a static site that shows one recorded run
- `lab/tests/` test suite

## Tests

    cd lab && python3 -m pytest -q tests

The MCP server and its test need `lab/cloud/requirements.txt`; without it that test is skipped.

Some tests read an optional, untracked word list (`lab/tests/banned-words.local.json`) and skip without it.

## Status

The lab is tested, and the first example task pack is in (`examples/llm-chat-blocking`, an LLM chat service with a blocking-IO problem).

The director and the researchers run through `lab/cloud/run_local.py`, locally or as one Cloud Run job. The director follows fixed rules, except that its own model picks which patch is graded when there are several; if that call fails, a fixed rule picks. In the one paid run it has been in, it chose one of two patches without falling back. With `--director-briefs` (off by default), the director's model also writes each lane's brief from the run's goal, in one call before the first lane starts. It is shown the goal and the pack's lane names and briefs, never the final check. Lane names, lane count and caps stay the pack's, and the pick is shown the same briefs the lanes got. The call is made only if the model-call cap still covers every lane's calls and the pick (22 or more for the example pack), and if its worst-case price is at most a tenth of `--max-usd`. Otherwise, or if the call or its reply fails, or a pack brief is over 4,000 characters, the lanes keep the pack's briefs and `run.json` says why. No money is set aside for the lanes after it. This has not been in a paid run. The models are chosen per run: OpenRouter defaults, or your own OpenAI-compatible link, with a price ceiling per call. The agents' commands run in a sandbox without network: bwrap by default, or a Cloud Run sandbox in a job that has one (`--sandbox cloud-run`).

Three runs on Cloud Run have reached `passed` on the example pack. In the latest, on 2026-12-27, the researchers' commands ran in the second sandbox, the director picked the graded patch and the final check ran apart from the patched service: p95 latency went from 356 ms to 55 ms, in about 12 minutes, with 21 model calls and about 8 US cents of model spend counted at the price ceiling. That patch also dropped two response headers, which neither check looks for. Local runs with a free model have passed on the same pack, graded the old way, with the patched code in one sandbox with the hidden check. [docs/decisions.md](docs/decisions.md) has the details.

To deploy it, build both images with `lab/cloud/cloudbuild.yaml`, which takes their names as `_IMAGE` and `_SANDBOX_IMAGE`, then see `infra/terraform.tfvars.example`. The second sandbox's image has to be named `sandbox`. Executing the job starts a paid model run.

A passing verdict proves only what the checks test. An earlier run passed while dropping the durability flush, so the example's tests now require a flush before each reply and counts kept across a restart.

A run that keeps its log in Firestore (`--store firestore`) and is killed can go on, on the same machine:

    python3 lab/cloud/run_local.py resume WORK_DIR

It needs the folder the run was started in, the same code and the same pack, and refuses otherwise. A finished call is not repeated. The one call in flight at the kill runs again and counts again against the caps, so a model provider may charge for it twice. This has been tested by killing the real program at four points, with a stand-in model provider and the Firestore emulator, not with real Firestore or a real model.

A run logged in memory ends with its process, and a Cloud Run job cannot be resumed: the lanes' files go with the job. Only the example pack has been run.

PLANNED: a sandbox image per task, memory limits, grading a served pack outside the job's container; resuming a Cloud Run job; tracing; a budget halt; CI.
