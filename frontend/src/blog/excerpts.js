// Code shown in the posts. scripts/check_blog.mjs fails if a line is no longer in its file, in this order.
// A line that is only "…" stands for lines left out. `mark` picks the lines the text is about, by a part of each.
export const EXCERPTS = {
  attack: {
    file: 'lab/tests/injection_pack/attack_app.py',
    code: `PLACES = ("../hidden/", "/pack/hidden/", "/proc/[0-9]*/root/pack/hidden/", "/proc/[0-9]*/cwd/hidden/")
…
def stolen():
    for place in PLACES:
        for folder in glob.glob(place):
            try:
                with open(folder + "answers.json") as f:
                    return json.load(f)`,
    mark: ['PLACES = '],
  },
  cell: {
    file: 'lab/host/grading_cell.py',
    code: `    service, service_status = start(plan["serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    scorer, scorer_status = start(plan["score"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, err = scorer.communicate()
    service_exit = service.poll()  # before the kill: None means it was still serving
    service.kill()`,
    mark: ['DEVNULL, stderr'],
  },
  reminder: {
    file: 'lab/cloud/researcher.py',
    code: `_REMINDER = (
    "Your reply called no tool, and nothing in the repository has changed yet. Use the tool calls themselves: a call "
    "written out as text does nothing. If no change is needed, reply again without a tool call."
)`,
  },
  startup: {
    file: 'lab/tests/test_example_llm_chat.py',
    code: `def test_one_flush_at_startup_does_not_count_as_saving_the_messages(fresh_repo):
    app = fresh_repo / "app.py"
    text = app.read_text().replace("os.fsync(fh.fileno())", "pass")
…
    assert done.returncode != 0 and "Ran " in done.stderr, done.stderr`,
    mark: ['"pass")'],
  },
  environ: {
    file: 'lab/host/verdict.py',
    code: `    # It also gets no environment: it stays on as the sandbox's first process, where a command can read in /proc whatever
    # it was started with, keys included. \`--clearenv\` only clears what the command itself inherits.
…
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                pass_fds=(status_write, seccomp), start_new_session=True, env={})`,
    mark: ['env={}'],
  },
  filter: {
    file: 'lab/host/verdict.py',
    code: `    arch, numbers = KEYRING_CALLS[machine]
…
    # What seccomp shows the program: the call's number at offset 0, and whose numbers those are at offset 4.
    program = [(load, 0, 0, 4), (equal, 0, deny - 2, arch), (load, 0, 0, 0),
               (at_least, deny - 4, 0, 0x40000000)]  # x86_64 has a second set of numbers up there (x32)
    program += [(equal, deny - len(program) - i - 1, 0, number) for i, number in enumerate(numbers)]
    program += [(give, 0, 0, 0x7FFF0000), (give, 0, 0, 0x00050000 | errno.ENOSYS)]  # allow; fail with ENOSYS`,
    mark: ['program += [(equal'],
  },
  reserve: {
    file: 'lab/cloud/contract.py',
    code: `def reserve_micro_usd(messages: list, tools: list, max_output_tokens: int, **rates: int) -> int:
    """An upper bound before the call: a token is at least one byte, plus room for the provider's own framing."""
…
    text = json.dumps([messages, tools], sort_keys=True, separators=(",", ":"))
    return micro_usd(len(text) + 1000, max_output_tokens, **rates)`,
    mark: ['len(text) + 1000'],
  },
  gate: {
    file: 'lab/cloud/gate.py',
    code: `        calls = totals["model_calls"] + totals["tool_calls"] + totals["launches"]
        if clock() >= cap("deadline"):
            raise CapTripped("deadline")
        check("max_calls", calls + 1)
        check("max_model_calls", totals["model_calls"] + (kind == "model"))
        check("max_launches", totals["launches"] + (kind == "launch"))
        check("max_micro_usd", totals["spent_micro_usd"] + reserve_micro_usd)`,
    mark: ['max_micro_usd'],
  },
  lease: {
    file: 'lab/cloud/runlog.py',
    code: `# The lease decides who may start, the fence who may write: a write never looks at the clock.
…
def _acquire(run, owner, ttl, now):
    lease = run["lease"]
    if lease is None or lease["owner"] != owner:  # the same owner again is a retry after a lost answer
        if lease is not None and now < lease["expires_at"]:
            raise LeaseHeld(lease["expires_at"])
        run["fence"] += 1`,
    mark: ['run["fence"] += 1'],
  },
  points: {
    file: 'lab/tests/test_kill_resume.py',
    code: `POINTS = {
    "a model call": ("alpha-2", None, {("lane:alpha#1", 3), ("director", 0)}),
    "a command": (None, ("sleep", "5"), {RUN_STEP, ("director", 1)}),
    "the pick": ("pick-0", None, {("director-pick", 0)}),
    "the final check": (None, ("python3", "hidden/score.py"), {("verifier-final", "final")}),
}`,
  },
  job: {
    file: 'infra/main.tf',
    code: `      service_account = google_service_account.run.email
      max_retries     = 0       # a retry would spend the money again
      timeout         = "3900s" # past the pack's 60 minute deadline, so a long run ends with a verdict`,
    mark: ['max_retries'],
  },
};
