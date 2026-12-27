import Post, { Claim, Code, Figure, Limits, Receipt, Section } from '../../components/Post.jsx';
import { Doors } from '../../components/BlogFigures.jsx';

export default function TwoDoors() {
  return (
    <Post
      slug="two-doors"
      lead="In our main runner, agents’ commands get no network, none of our files and a cleared environment. Both of these holes were there anyway."
      built="An empty environment for the sandbox itself, a filter on three system calls, and a self-check that tries both from inside before a paid run."
      seen="In tests with throwaway keys on one x86_64 machine, and in a Cloud Run job’s self-check on 26 Dec 2026."
      open="The filter’s aarch64 numbers have never run. Nothing limits memory or process count."
    >
      <Section title="What was already shut">
        <Claim by={<Receipt kind="code" file="lab/host/verdict.py">One function lists what a sandbox may see.</Receipt>}>
          <p>This is about runs of <code>run_local.py</code>, on a laptop or in the Cloud Run job. There, every command an agent runs goes through <a href="https://github.com/containers/bubblewrap">bubblewrap</a> (<code>bwrap</code>). The command gets namespaces of its own, a network with no way out, a read-only <code>/usr</code>, an empty <code>/tmp</code> and the repo. The process that starts it holds the model key.</p>
          <p>Our other way to run, a local minikube cluster, is not covered here. Agents there work in a pod that does have network access.</p>
        </Claim>
        <Figure caption="Runs of run_local.py. The first of the open ones was shut on 24 Dec 2026, the other two on 25 Dec."><Doors /></Figure>
      </Section>

      <Section title="Door one: the sandbox’s own process">
        <Claim by={<Receipt kind="test" file="lab/tests/test_selfcheck.py">Plants a variable on the host and looks for it from inside.</Receipt>}>
          <p>We passed <code>--clearenv</code>, and a command that printed its environment found nothing of ours. But that option clears what the command inherits. <code>bwrap</code> stays on as the first process inside the sandbox, and it had been started the ordinary way, with everything our process had.</p>
          <p>Linux shows a process’s starting environment in <code>/proc/&lt;pid&gt;/environ</code>. So a command could look up process 1 and read the model key. A review found it before the first paid run in the cloud.</p>
        </Claim>
        <p>The fix is one argument: start <code>bwrap</code> with an empty environment as well.</p>
        <Code of="environ" />
      </Section>

      <Section title="Door two: the kernel’s keyrings">
        <Claim by={<Receipt kind="log" file="docs/decisions.md">Tried on a developer machine, with a throwaway keyring.</Receipt>}>
          <p>Linux can hold keys in the kernel, in keyrings that belong to a session or a user. <code>bwrap</code> does not wall them off. Code in a sandbox could read a key from the session that started it, erase that keyring, and leave a key that the next run could read. The last one means two runs that should share nothing had a mailbox.</p>
          <p>A new session keyring for each sandbox looked like the answer. It is not enough, because the user’s keyrings answer to fixed ids of their own. So the calls themselves had to go.</p>
        </Claim>
        <Claim by={<Receipt kind="test" file="lab/tests/test_keyring.py">Every special keyring id, the 32-bit calls, and the key list.</Receipt>}>
          <p>A seccomp filter now makes <code>add_key</code>, <code>request_key</code> and <code>keyctl</code> look as if the kernel never had them. System call numbers differ between kinds of machine, so the filter first checks which kind a call is made for, and refuses all calls of any other kind.</p>
        </Claim>
        <Code of="filter" />
        <Claim by={<Receipt kind="code" file="lab/host/verdict.py">No numbers for this machine, no sandbox.</Receipt>}>
          <p>On a machine whose numbers we have not listed, no sandbox starts at all. An unknown machine is a reason to stop, not to run without the filter.</p>
          <p>One file was left. <code>/proc/keys</code> lists the names of keys without any of those calls, so it is covered with <code>/dev/null</code>. That has a price: a command in a sandbox can no longer start a sandbox of its own with a fresh <code>/proc</code>. The outer sandbox used for <a href="/blog/graded-apart/">grading apart</a> has to do that, so it alone stays uncovered. It runs our supervisor. The two inside it are covered.</p>
        </Claim>
      </Section>

      <Section title="Try the doors before paying">
        <Claim by={<><Receipt kind="code" file="lab/cloud/selfcheck.py">“Not knowing is not clean.”</Receipt><Receipt kind="cloud" file="docs/decisions.md">Passed in the job on 26 Dec, with no model call.</Receipt></>}>
          <p>Both holes were in a sandbox we had described as closed, so the description is no longer the evidence. Before a Cloud Run job calls a model, a self-check plants a secret file and a secret variable on the host side and sends a probe into the sandbox to look for them. The probe also tries the network, the metadata server, the keyrings and the key list.</p>
          <p>Anything the probe reaches is a problem, and so is a probe that does not report back. The job starts the run only if the list of problems is empty. The tests check the checker as well: they weaken the sandbox in known ways and expect each one to be reported.</p>
        </Claim>
      </Section>

      <Section title="What is still open">
        <Limits>
          <p>Only bwrap stands between candidate code and the Cloud Run job’s identity and model key, which are in the same container. Google does not document bwrap as supported there.</p>
          <p>Nothing limits memory or process count. A fork bomb is not contained.</p>
          <p>The director’s sandbox in the local minikube setup has the filter, but its <code>/proc/keys</code> is not covered, and the filter has not been tried with the real command-line tool.</p>
          <p>Two doors were found. That is not proof that there is no third.</p>
        </Limits>
      </Section>
    </Post>
  );
}
