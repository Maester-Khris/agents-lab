# Extraction notes (imported 2026-12-17 from free-agent/research-lab, code only)

Goal: a domain-agnostic agent lab. A task pack (goal, target repo, protected files, hidden check, caps) goes in; a director and sandboxed researchers work on it; a check the agents cannot see gives the verdict. No application data, no application logic.

## Left behind in free-agent (the MediCoord triage application)
replay test (lab.py), transcript sets, lanes (rating/questions), floor test, devval, held-out replay and confirm, build_sets, the held-out and result data.

## Generic, keep as is (review each)
job/wrapper (run, job, hook, ratelimit, router, check_report), host/quota.py, host/run_config.py, host/launch.sh, host/director-login.sh, pod runtime (omni_gate, init-workspace, pod-agent, Dockerfile, settings, mcp.json).

## Generalise before first commit (still carry triage wording or paths)
host/director.py (triage prompts), job/pod/{preflight,eval_runner,try_change,finding,ledger}.py, SPEC.md, START.md, rules.md, RUN.md, codemap.md, job/k8s/*.yaml (names, storage), job/wrapper/hook.py (protected-file list is MediCoord paths; must come from the task pack), tests for the above.
