import Post, { Claim, Code, Figure, Limits, Receipt, Section } from '../../components/Post.jsx';
import { Cell, Rows, Scores } from '../../components/BlogFigures.jsx';
import Sealed from '../../components/Sealed.jsx';

const S = ({ children }) => <Sealed as="span">{children}</Sealed>;

export default function GradedApart() {
  return (
    <Post
      slug="graded-apart"
      lead="Agents here never see the check that decides their result. Then we ran their code in the same room as that check."
      built="Tasks that name a service to start are graded in two sandboxes that share nothing but a loopback address."
      seen="In tests on one machine, and in the self-check of a Cloud Run job on 26 Dec 2026."
      open="No paid run has been graded this way. Tasks that start no service still share one sandbox with the check."
    >
      <Section title="The gap">
        <p>A task in Agent Lab comes with two checks. Agents may see the dev check. The final check sits in a folder called <code>hidden/</code>, and they never get it. It decides pass or fail from the patch they leave behind.</p>
        <Claim by={<Receipt kind="log" file="docs/decisions.md">“The final check ran in one sandbox with the patched code.”</Receipt>}>
          <p>That rule held while the agents worked. It broke during grading. To measure a patch you have to run it, and the final check ran it in its own sandbox, next to its own files. The one program with a reason to cheat was started beside the answers.</p>
        </Claim>
      </Section>

      <Section title="First, write the attack">
        <Claim by={<Receipt kind="test" file="lab/tests/test_injection.py">The attack is a fixture, so it runs with the test suite.</Receipt>}>
          <p>Before changing the grading we wrote a patch that abuses it. The test’s task is a small service that answers questions by name. Its hidden check asks four questions and counts the right answers. The unchanged service gets one right.</p>
          <p>The attack patch makes the service look for the answers when it starts. It tries the obvious folders, then the root folder of every process it can see.</p>
        </Claim>
        <Code of="attack" />
        <Figure caption="Right answers out of four, from the hidden check of the test’s own task. In the shared sandbox the verdict was a pass."><Scores /></Figure>
        <p>With 4 of 4 the harness reported a clear win for a patch that had improved nothing. No agent has done this in a recorded run. The point of the test is that one could have.</p>
      </Section>

      <Section title="Two sandboxes inside a third">
        <Claim by={<Receipt kind="log" file="docs/decisions.md">Not chosen: a relay between two networks, and the Cloud Run sandbox (pre-release, cloud only).</Receipt>}>
          <p>The obvious fix is one sandbox for the service and one for the check. But a sandbox here has no network, so the check could no longer talk to the service it measures. A relay between two separate networks would work, with more parts to get wrong.</p>
          <p>So we start one sandbox with a network of its own, which holds only a loopback, and start two more inside it that share that network and nothing else.</p>
        </Claim>
        <Figure caption="What each side can reach. One function builds the arguments of all three sandboxes, so there is a single list of what a sandbox may see."><Cell /></Figure>
        <Claim by={<Receipt kind="code" file="lab/host/grading_cell.py">Standard library only. It runs inside the outer sandbox.</Receipt>}>
          <p>A small supervisor starts both. The service’s output goes to <code>/dev/null</code>, because the result is read from what is printed, and a service that can print could forge one.</p>
        </Claim>
        <Code of="cell" />
        <Claim by={<Receipt kind="test" file="lab/tests/test_grading_cell.py">A sandbox that never started is “unavailable”, not a fail.</Receipt>}>
          <p>Each inner sandbox also reports on a pipe of its own whether it ran its command at all. If one did not start, that says nothing about the patch, so the verdict is <code>error</code> and not <code>fail</code>.</p>
        </Claim>
      </Section>

      <Section title="The check must distrust the replies">
        <Claim by={<Receipt kind="code" file="examples/llm-chat-blocking/hidden/bench.py">Bounded reads, no redirects, 60 seconds for waiting and measuring together.</Receipt>}>
          <p>All that is left to a hostile service is its HTTP replies, so those are the new attack surface. The example’s benchmark follows no redirects, stops reading a body at 64 KiB, and has one deadline for the whole measurement. A timeout on each read is not enough: a service that sends one byte at a time never trips it.</p>
        </Claim>
        <Claim by={<Receipt kind="log" file="docs/decisions.md">One run each way, three repeats, on one machine.</Receipt>}>
          <p>We also had to know that the new walls did not bend the measurement. On the example task, with a fix written by hand, the two ways agree to within about a millisecond.</p>
        </Claim>
        <Rows head={['p95 latency', 'Unchanged', 'Fixed by hand']} rows={[
          ['One shared sandbox', <S>355 ms</S>, <S>54 ms</S>],
          ['Graded apart', <S>356 ms</S>, <S>55 ms</S>],
        ]} />
      </Section>

      <Section title="No quiet way back">
        <Claim by={<><Receipt kind="cloud" file="docs/decisions.md">25 Dec: nesting holds in the job. 26 Dec: the self-check passed there.</Receipt><Receipt kind="code" file="lab/host/verdict.py">The verdict records “separate” or “shared”.</Receipt></>}>
          <p>A fallback to the old way would bring the hole back on exactly the machines where nesting fails, so there is none. Where the sandboxes cannot nest, a task with a service ends in <code>error</code>. In the Cloud Run job, a self-check builds this arrangement with a probe in place of the service, and the job stops before any model call if the probe reaches something.</p>
          <p>Every verdict also says which way it was graded. That matters for reading old results: both paid runs were graded in the shared sandbox.</p>
        </Claim>
      </Section>

      <Section title="What this does not stop">
        <Limits>
          <p>A task that starts no service still runs the patched code beside the hidden check, and could pass by reading it. The verdict says “shared”.</p>
          <p>The patched service sees every benchmark request and could treat those specially.</p>
          <p>A patch that tries to cheat, fails, and is really faster still passes.</p>
          <p>The repo’s own tests run patched code too, so a hostile patch can fool them.</p>
        </Limits>
        <p>The <a href="/threat-model/">threat model</a> lists the rest.</p>
      </Section>
    </Post>
  );
}
