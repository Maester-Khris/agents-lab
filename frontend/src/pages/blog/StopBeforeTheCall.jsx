import Post, { Claim, Code, Figure, Limits, Receipt, Section } from '../../components/Post.jsx';
import { CapBar, GateFlow } from '../../components/BlogFigures.jsx';

export default function StopBeforeTheCall() {
  return (
    <Post
      slug="stop-before-the-call"
      lead="An agent decides how many model calls it makes. Something else has to decide how many it may, and it has to decide first."
      built="A gate in front of every model call, tool call and launch, checked and written in one transaction."
      seen="In tests that trip each cap, and in both paid Cloud Run runs: $0.023 and $0.029 counted, against a cap of $0.50."
      open="A budget halt outside the code. And the cap covers model spend only, not compute."
    >
      <Section title="An alert is not a limit">
        <Claim by={<Receipt kind="log" file="docs/decisions.md">From Google’s documentation, checked 22 Dec 2026.</Receipt>}>
          <p>Cloud Run has spend caps, and we set one. It acts on an estimate, not instantly, and what goes over is still billed. Actual costs usually show up within a day, sometimes later. A loop that calls a model can do its damage well inside that window, and the model provider bills separately anyway.</p>
          <p>So the cloud’s cap and alerts are the backstop, and the limit that acts is in our code, before the call.</p>
        </Claim>
      </Section>

      <Section title="Reserve the worst case">
        <Claim by={<Receipt kind="code" file="lab/cloud/contract.py" />}>
          <p>Before a call nobody knows what it will cost. But there is a ceiling. A token is at least one byte, so the length of the request bounds the input, and the output limit bounds the reply. The gate prices both at the most a token may cost and counts that amount as spent before the call is made.</p>
        </Claim>
        <Code of="reserve" />
        <Claim by={<Receipt kind="test" file="lab/tests/test_gate.py">The test’s own numbers, in millionths of a dollar.</Receipt>}>
          <p>The estimate is rough on purpose. It is too high for almost any real text, and that is the right direction to be wrong in. When the reply arrives, its real cost replaces the reserve and the difference is free again.</p>
        </Claim>
        <Figure caption="From the test: with 900 of 1,000 reserved, a fourth 300 is refused, while a call that reserves exactly 100 still fits."><CapBar /></Figure>
      </Section>

      <Section title="Check and write in one step">
        <p>If checking the cap and recording the call were two steps, two callers could both read “room for one more” and both go. So one transaction reads the totals, decides, and writes the call down.</p>
        <Figure caption="The order matters. A process that lost the run is turned away before it is even shown a recorded answer, and a recorded answer is served even after the deadline."><GateFlow /></Figure>
        <Claim by={<Receipt kind="test" file="lab/tests/test_gate.py">64 calls of 200 on 16 threads, against a cap of 1,000. Exactly five get in.</Receipt>}>
          <p>The gate itself is short. It fails closed: a cap that is missing, infinite or not a number refuses the call, and so does a model call that reserves nothing.</p>
        </Claim>
        <Code of="gate" />
      </Section>

      <Section title="The price has to be true">
        <Claim by={<Receipt kind="code" file="lab/cloud/model_calls.py">The ceiling is sent as the provider’s maximum price.</Receipt>}>
          <p>The arithmetic is only as good as its prices. Our default provider, OpenRouter, routes a call to one of many hosts and lists the cheapest one’s price. Count with that and the total is too low. So each call to it carries a price ceiling, the same number the gate counts with, and a host that costs more is not used.</p>
          <p>Retries are the other leak. Client libraries like to retry on their own, and each try can be billed. We switch that off. The harness does its own retries, and each goes back through the gate as one more call, with a new reserve.</p>
        </Claim>
        <Claim by={<Receipt kind="code" file="lab/cloud/runlog.py">Lost tries stay in the total.</Receipt>}>
          <p>If a call fails or the process dies halfway, we cannot know whether the provider will charge for it. Its reserve stays counted.</p>
        </Claim>
      </Section>

      <Section title="What the gate does not cover">
        <Limits>
          <p>Compute. The job’s time limit bounds it, and the gate does not count it.</p>
          <p>A call that costs more than its reserve. It is paid, and its real cost counts against the cap. Later calls are refused only once their own reserve no longer fits under it.</p>
          <p>Processes that share no log. By default a local run keeps its log in memory, and its caps end with the process.</p>
          <p>Waste. Two paid runs stayed far under the money cap, but both researchers of the second used every one of their ten model calls.</p>
        </Limits>
      </Section>
    </Post>
  );
}
