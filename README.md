# agents-lab

An application-agnostic harness for long-running research agents. Give it a repo and a goal. Agents work in a sandboxed local cluster (minikube); a check they are not shown grades the result.

## How it works

A **task pack** (`task.json` in a folder) describes the job:

- the goal, and an optional repo (a path, or a URL and ref)
- protected paths the agents may not change
- a visible dev check and a hidden final check (command, metric, direction)
- one to four lanes, each with a brief, and caps on time, runner requests and model calls

The pack's `hidden/` folder is never mounted in the pod. The verdict runs on the host, from the saved patch, in a sandbox without network. One limit: the candidate's code runs in the same sandbox as the hidden check, so hostile code could read the check or fake its output. A separate verifier is planned. The repo reaches the pod as a git bundle on a work branch with no remote, so nothing can be pushed. `SPEC.md` and `START.md`, the documents the agents read, are generated from the pack and never contain the final check's command.

## Layout

- `examples/` example task packs (`llm-chat-blocking`: a small chat service with a hidden blocking path)
- `lab/host/` director, launcher (`launch.sh`) and run settings
- `lab/job/wrapper/` task pack loader, hook, preflight, report gate, spec generator
- `lab/job/pod/` rules and tools inside the pod
- `lab/job/k8s/` cluster manifests, namespaced from the pack
- `lab/cloud/` first pieces of the cloud layer, local for now: run record and event log (in memory), caps and admission gate, MCP server for the researcher's tools, verifier (capped dev check, pass or fail final verdict)
- `lab/tests/` test suite

## Tests

    cd lab && python3 -m pytest -q tests

The MCP server and its test need `lab/cloud/requirements.txt`; without it that test is skipped.

Some tests read an optional, untracked word list (`lab/tests/banned-words.local.json`) and skip without it.

## Status

The lab is tested, and the first example task pack is in (`examples/llm-chat-blocking`, an LLM chat service with a blocking-IO problem). The pieces in `lab/cloud/` are tested on their own; no agent uses them yet. PLANNED: the researcher agent, running the verifier apart from the candidate's code, and a cloud director deployed on Cloud Run with Terraform.
