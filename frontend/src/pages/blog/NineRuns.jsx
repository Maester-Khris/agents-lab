import Post, { Claim, Code, Figure, Limits, Receipt, Section } from '../../components/Post.jsx';
import { Ledger } from '../../components/BlogFigures.jsx';
import Sealed from '../../components/Sealed.jsx';

const S = ({ children }) => <Sealed as="span">{children}</Sealed>;

export default function NineRuns() {
  return (
    <Post
      slug="nine-runs"
      lead="The harness had passed its tests with a scripted model. Then a real model used it, and the first result was a patch made of cache files."
      built="A fix or a changed setting for each harness problem below, most with a test that fails without it."
      seen="Seven local runs with free models and two paid runs on Cloud Run, all recorded."
      open="A second task. Everything here is one small chat service, so none of it is a success rate."
    >
      <Section title="The task, and the record">
        <Claim by={<Receipt kind="code" file="examples/llm-chat-blocking/task.json">The goal names no cause. Passing takes <S>a 10% gain.</S></Receipt>}>
          <p>The task is a chat service that handles one request at a time. The goal asks for better latency and throughput and does not say what is wrong. A hidden benchmark sends requests from <S>eight clients</S> at once and compares <S>the slowest 5%</S> before and after the patch.</p>
        </Claim>
        <Figure caption={<>Runs 1 to 7 are the ones on the <a href="/runs/">Runs</a> page, 23 and 24 Dec 2026; their full records are not published. Runs 8 and 9 are the two paid ones, 24 Dec 2026.</>}><Ledger /></Figure>
      </Section>

      <Section title="A patch made of cache files">
        <Claim by={<><Receipt kind="run">Changed files: two <code>.pyc</code> files, one under the protected <code>tests/</code>.</Receipt><Receipt kind="test" file="lab/tests/test_verdict.py">A patch with compiled Python fails.</Receipt></>}>
          <p>The model spent its ten calls reading and running the tests. It changed no source file, but running Python leaves compiled files behind, and the workspace saved those as its patch. One was under <code>tests/</code>, which no patch may touch, so the verdict was <S>a fail</S>, for the wrong reason.</p>
          <p>Leaving those files out of the patch fixed the noise. Refusing them at grading closed something worse: Python can run a compiled file instead of the source next to it, so a planted one could replace code that nobody is allowed to change.</p>
        </Claim>
      </Section>

      <Section title="Tool calls written as prose">
        <Claim by={<Receipt kind="run">Six model calls, three tool calls, an empty patch.</Receipt>}>
          <p>In the second run the model sometimes answered with the text <code>{'{"tool": "read", "path": "app.py"}'}</code> and no tool call. To the harness, a reply without a tool call means “I am finished”. It submitted an empty patch and asked for a report.</p>
          <p>Now a researcher whose checkout is unchanged gets one reminder, in plain words. A second reply without a tool call is taken as meant, because “no change is needed” is a legitimate answer.</p>
        </Claim>
        <Code of="reminder" />
      </Section>

      <Section title="The patch that lost data">
        <Claim by={<><Receipt kind="run">The patch’s own comment: “os.fsync(fh.fileno()) removed for performance”.</Receipt><Receipt kind="code" file="examples/llm-chat-blocking/source/tests/test_app.py">Kills the service after one reply, then starts it again.</Receipt></>}>
          <p>The third run was the first to <S>pass, with p95 latency down 83%</S>. Reading the patch was less pleasant. It had made the server threaded, which was the real fix. It had also removed the flush to disk and moved the message count into memory. A crash of the machine could lose a message the client had been told was saved, and a restart set every count back to one.</p>
          <p><S>Every check we had was green.</S> The model did what we measured. So the goal now says that saved messages must stay safe, and the repo’s tests ask for a flush before each reply and a count that survives a restart.</p>
        </Claim>
        <Claim by={<Receipt kind="test" file="lab/tests/test_example_llm_chat.py">Tests of the task’s tests.</Receipt>}>
          <p>That first test had a hole too: one flush of any file at startup would have satisfied it. We test the task’s own tests now, by handing them services that are broken in known ways.</p>
        </Claim>
        <Code of="startup" />
      </Section>

      <Section title="The provider says no">
        <Claim by={<Receipt kind="code" file="lab/cloud/model_calls.py">Waits of 30 and 90 seconds. Any other retryable error gets one more try.</Receipt>}>
          <p>Run six ended after two model calls: one researcher got a 404, the other a 429, and a rate limit was treated like any other error. A researcher now waits a rate limit out. Each new try goes back through the spending gate as a call of its own, so waiting cannot become a way round the caps. A 404 still ends that researcher’s work.</p>
        </Claim>
      </Section>

      <Section title="When the dev check is not enough">
        <Claim by={<Receipt kind="run"><S>p95 370 ms before, 359 ms after.</S> The other researcher’s model timed out.</Receipt>}>
          <p>In run seven, with a smaller model, the patch replaced a file re-read with a counter. That is a real improvement, and it passed the check the agents can see. The server still took one request at a time, so requests still queued. The gain was <S>3%</S> and the bar is <S>10%.</S></p>
          <p>Nothing was changed after this one. <S>It is the case the hidden check exists for.</S></p>
        </Claim>
      </Section>

      <Section title="Then on Cloud Run">
        <Claim by={<Receipt kind="cloud" file="docs/decisions.md">First run 3 min 47 s, second 4 min 53 s.</Receipt>}>
          <p>The first paid run <S>passed</S> and still showed two faults. One researcher’s replies were cut at 4,000 output tokens, and it handed in an empty patch. The other’s patch carried its scratch benchmark along with the fix.</p>
          <p>We raised the limit to 16,000 tokens, and new files whose path starts with <code>scratch</code> now stay out of a patch. Researchers are told so. A real new file with such a name would be left out too, and we accept that.</p>
          <p>In the second run both researchers returned a patch, and the graded one changes only <code>app.py</code>. The next gap was then visible: that patch was graded because its researcher is listed first. The other was never graded, and only its hash was kept.</p>
        </Claim>
      </Section>

      <Section title="What nine runs do not show">
        <Limits>
          <p>How often a run passes. The runs differ in model, settings and harness version, so they cannot be averaged.</p>
          <p>Anything about another codebase. Only the example task has been run.</p>
          <p>Whether agents use the dev check well. In both paid runs, neither researcher used it.</p>
          <p>Whether the model that now picks between patches picks well. It has not been in a paid run.</p>
        </Limits>
      </Section>
    </Post>
  );
}
