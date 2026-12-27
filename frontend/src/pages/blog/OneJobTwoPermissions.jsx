import Post, { Claim, Code, Figure, Limits, Receipt, Section } from '../../components/Post.jsx';
import { JobMap, Rows } from '../../components/BlogFigures.jsx';

export default function OneJobTwoPermissions() {
  return (
    <Post
      slug="one-job-two-permissions"
      lead="An agent run is untrusted code with a budget. This is how little of Google Cloud it takes today, and what that setup still lacks."
      built="One Cloud Run job, set up by Terraform. Its identity may read and write the project’s Firestore, and read one secret."
      seen="Two paid runs on 24 Dec 2026, and a self-check of the current sandboxes in the job on 26 Dec."
      open="A separate identity for candidate code, memory limits, tracing, a budget halt, and CI."
    >
      <Section title="Why one job">
        <Claim by={<Receipt kind="log" file="docs/decisions.md">“Splitting the director and the researchers is not needed for this.”</Receipt>}>
          <p>The design we started from had a director woken by a queue, and researchers in jobs of their own. We have not built that. Director, researchers and verifier run in one process in one job, and a run takes minutes. When it ends, nothing is left running.</p>
        </Claim>
        <Figure caption="What the job can reach. Orange lines are its two Google Cloud permissions."><JobMap /></Figure>
      </Section>

      <Section title="Two grants, and a key we never typed into Terraform">
        <Claim by={<><Receipt kind="code" file="infra/main.tf" /><Receipt kind="test" file="infra/tests/job.tftest.hcl">Nine offline tests with a mocked provider pin the grants and the wiring.</Receipt></>}>
          <p>A job deployed without an identity runs as the project’s default one, and that can come with the Editor role. So the job names its own. It has two grants. One lets it read one secret, the model key. The other is Firestore’s ordinary user role. We use it for run records, but it covers the whole project: the job could read and write any data kept in Firestore there.</p>
          <p>Terraform creates the secret empty. Its value is added by hand, so it is in neither the repository nor the Terraform state.</p>
        </Claim>
        <Code of="job" />
        <Claim by={<Receipt kind="test" file="infra/tests/job.tftest.hcl">Compares the job’s limit with the example task’s own.</Receipt>}>
          <p>Two of the job’s settings are about money and evidence. A retry is a second paid run, so there are none. And the job’s time limit has to be longer than the task’s: the example allows itself 60 minutes and the job allows 65. The other way round, the platform would kill a long run before it could record a verdict.</p>
          <p>The job’s command is the self-check and then the run. If the <a href="/blog/two-doors/">sandbox has an open door</a>, no model is called. The four limits on what a run may cost have no default values, so nobody can deploy without choosing them.</p>
        </Claim>
      </Section>

      <Section title="Ask the platform first">
        <Claim by={<Receipt kind="cloud" file="docs/decisions.md">Short jobs in one region. One run each shows what can work, not how reliably.</Receipt>}>
          <p>Several designs rested on things we believed about Cloud Run, so we tried those with throwaway jobs before building on them. Two answers changed the plan.</p>
        </Claim>
        <Rows head={['Question', 'Answer', 'What it changed']} rows={[
          ['Does an identity with no roles get no token?', 'It still gets one. Every listing we tried with it was refused.', 'The token must reach nothing, so “no roles” also needs “no way out”.'],
          ['Does bwrap start in a job?', 'Yes, with every namespace, also as an ordinary user.', 'bwrap carried the first cloud verdict.'],
          ['Can a Cloud Run sandbox see the job’s files?', 'With an image of its own, no. Without one, it read a file we had planted.', 'A rule: never run candidate code there without one.'],
          ['Can egress be denied?', 'Yes. Behind a private network with a deny-all rule, a job reached neither the internet nor Google’s APIs.', 'Nothing yet. The deployed job does not block egress.'],
        ]} />
      </Section>

      <Section title="What two runs cost">
        <Claim by={<Receipt kind="cloud" file="docs/decisions.md">Model spend is counted at the price ceiling, so it is an upper figure.</Receipt>}>
          <p>Compute for the second run is about $0.013 at list price, which falls within the monthly free tier. We have not checked the bill, or measured what an idle day costs. For Firestore the free daily quota should cover it at this size.</p>
        </Claim>
        <Rows head={['24 Dec 2026', 'Time', 'Model calls', 'Model spend']} rows={[
          ['First run', '3 min 47 s', '16', '$0.023'],
          ['Second run', '4 min 53 s', '20', '$0.029'],
        ]} />
      </Section>

      <Section title="The wall that is missing">
        <p>Candidate code runs in the same container as the model key and the job’s identity, and only bwrap keeps them apart. We accepted that to get a first verdict. The decision for later is that candidate code gets an identity with no roles and no network.</p>
        <Claim by={<><Receipt kind="unpublished">Trial of 26 Dec 2026: three runs of one script, no model call.</Receipt><Receipt kind="code" file="lab/host/verdict.py">Grading takes the sandbox to use as an argument.</Receipt></>}>
          <p>The nearest step is Cloud Run’s own sandbox, a pre-release feature. In a trial it kept the job’s files, environment and network out of reach, and the limits we set, on each process’s memory and on the number of processes, held. Nothing limited the memory of the sandbox as a whole, which it shares with the job. But bwrap would not start inside it, and <a href="/blog/graded-apart/">grading a service apart</a> needs sandboxes within a sandbox.</p>
          <p>So the plan has narrowed. Agents’ commands and the dev check can move there, and grading a service stays in bwrap. Grading already runs its commands in whichever sandbox it is handed. The Cloud Run one is not written yet, and no run uses it.</p>
        </Claim>
      </Section>

      <Section title="Not there yet">
        <Limits>
          <p>No tracing. What we know about a run is its event log.</p>
          <p>No budget halt and no CI. Tests, builds and deploys are run by hand.</p>
          <p>A killed job is lost. <a href="/blog/killed-and-resumed/">Resume</a> works on one machine only.</p>
          <p>Two runs of one example task. They show that the path works end to end, not how often.</p>
        </Limits>
      </Section>
    </Post>
  );
}
