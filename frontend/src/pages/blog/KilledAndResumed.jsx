import Post, { Claim, Code, Figure, Limits, Receipt, Section } from '../../components/Post.jsx';
import { Timeline } from '../../components/BlogFigures.jsx';

export default function KilledAndResumed() {
  return (
    <Post
      slug="killed-and-resumed"
      lead="A run is a chain of paid calls and edits to files. When its process dies, we want both back, and we do not want to pay twice."
      built="Resume on the same machine, in the folder the run started in, with its log in Firestore."
      seen="The real program, killed at four points and resumed, with a stand-in model provider and the Firestore emulator."
      open="Real Firestore, a real model or a power cut. And a Cloud Run job: its files go when it ends."
    >
      <Section title="Replay, not a snapshot">
        <Claim by={<><Receipt kind="code" file="lab/cloud/runlog.py">“Written before and after it runs.”</Receipt><Receipt kind="code" file="lab/cloud/researcher.py">The graph has no checkpoints of its own.</Receipt></>}>
          <p>Researchers are LangGraph state machines, and LangGraph can save its state. We did not use that. A saved state says where the graph was. It does not say whether the call it was making went out.</p>
          <p>Instead every model and tool call is written to a log twice: as started, before it is made, and as finished, with its answer. To resume, the program simply runs again from the top. Each finished call is answered from the log, and the first one without an answer is where the work goes on.</p>
        </Claim>
        <Claim by={<Receipt kind="code" file="lab/cloud/runlog.py">A different request for the same step is a conflict.</Receipt>}>
          <p>This only works if the program asks the same questions in the same order. The log keeps a hash of each request, and a replay that asks something else is stopped. Even the note telling a model how many calls it has left is worked out from logged values, so that it reads the same the second time.</p>
        </Claim>
      </Section>

      <Section title="The log does not hold the files">
        <Claim by={<Receipt kind="code" file="lab/cloud/researcher_tools.py">A checkpoint after every write, run or submit, failed ones too.</Receipt>}>
          <p>Replaying “wrote app.py” from the log does not write <code>app.py</code>. So each tool call that can change files also saves the whole difference from the starting commit, and the log keeps its hash. On resume the checkout is rebuilt from the last one.</p>
          <p>That is needed most when the kill lands during a command. The files are then half changed by something the log never saw finish. The rebuild throws that half away, and the command runs again on clean files.</p>
        </Claim>
      </Section>

      <Section title="The process that is not quite dead">
        <p>The nastier case is two processes that both think the run is theirs. The first may only have been slow.</p>
        <Claim by={<Receipt kind="code" file="lab/cloud/run_local.py">A lease of 60 seconds, renewed every 15.</Receipt>}>
          <p>Two mechanisms split the job. A lease decides who may start: its owner renews it, and nobody else can take the run while it lasts. A fence decides who may write. It is a number that goes up with each new owner, and every write carries it. An old owner that wakes up writes with an old number and is refused.</p>
          <p>Writes never look at the clock. Clocks on two machines may disagree, and a check on time can go stale between looking and writing. The number cannot.</p>
        </Claim>
        <Code of="lease" />
        <Figure caption="A kill during the fourth call. That call is counted twice, because the provider may charge for it twice."><Timeline /></Figure>
      </Section>

      <Section title="Refuse before touching anything">
        <Claim by={<Receipt kind="test" file="lab/tests/test_resume.py">Changed code, a changed pack, missing files, a folder in use.</Receipt>}>
          <p>A replay under different code can go wrong quietly. So before it writes anything, resume checks that no other process has the folder, that the harness’s code and the task are the ones the run started with, and that every file the replay will read still matches its recorded hash. If one of these fails it says which, and leaves the run as it was.</p>
        </Claim>
      </Section>

      <Section title="Kill it and count">
        <Claim by={<Receipt kind="log" file="docs/decisions.md">Tested with the emulator only. These tests skip on a machine without it.</Receipt>}>
          <p>The test starts the real program the way a user does and kills it with <code>SIGKILL</code>, so nothing gets to tidy up. It does that at four points.</p>
        </Claim>
        <Code of="points" />
        <Claim by={<Receipt kind="test" file="lab/tests/test_kill_resume.py">The stand-in provider’s request file is the witness.</Receipt>}>
          <p>Our own log is not a fair witness here, so the stand-in provider keeps a list of the requests it received. A run that is never killed makes 15. Killed during a command or during the final check, it still makes 15. Killed during a model call or the director’s pick, it makes 16, and the extra one is the request that was in flight. The final patch is the same each time.</p>
          <p>That is the claim we make: finished calls are never repeated, and the call in flight is. “No repeats at all” would be false.</p>
        </Claim>
      </Section>

      <Section title="Rough edges">
        <Limits>
          <p>A Cloud Run job cannot be resumed. Checkpoints and large tool results are on the job’s disk, which is gone when it ends. They would have to be stored outside it, and how is not decided.</p>
          <p>Time spent dead counts against the run’s deadline.</p>
          <p>If the store cannot be reached, resume can take several minutes to give up, and prints nothing meanwhile.</p>
          <p>Files that the repo’s own ignore rules cover are not in a checkpoint, so a rebuilt checkout lacks them.</p>
        </Limits>
      </Section>
    </Post>
  );
}
