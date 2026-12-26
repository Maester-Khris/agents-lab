import Shell from '../components/Shell.jsx';
import Walk from '../components/Walk.jsx';
import Replay from '../components/Replay.jsx';
import LatencyRig from '../components/LatencyRig.jsx';
import Contract from '../components/Contract.jsx';
import GradingCell from '../components/GradingCell.jsx';
import Sealed from '../components/Sealed.jsx';
import Status from '../components/Status.jsx';
import { pct } from '../lib/format.js';
import { verdict } from '../lib/timeline.js';
import { PROVES } from '../lib/words.js';
import './Home.css';

const BUILT = ['Task packs', 'Director and researchers, locally or in a Cloud Run job', 'Caps', 'Event log, in memory or Firestore', 'Dev check', 'Final verdict', 'Grading apart from the hidden check, for tasks that start a service'];
const PLANNED = ['Sandbox image per task', 'Memory limits for patched code', 'Resuming a Cloud Run job', 'Tracing', 'Budget halt', 'CI'];

export default function Home() {
  return (
    <Shell>
      <Walk />

      <section className="band on-glass">
        <div className="wrap h-replay">
          <div className="h-replay-text">
            <h2 className="title rise">Watch a whole run.</h2>
            <p className="lead">This is the record of one real run, not a mock-up. Every block is a model call or a tool call, at its recorded length. Drag across it to read any moment.</p>
          </div>
          <Replay />
          <p className="small mute h-note">One run on an example task, a chat service with a blocking problem. Free model, graded before the service and the hidden check were separated. {PROVES} <a href="/run/">See every step of this run</a></p>
        </div>
      </section>

      <section className="band on-sodium">
        <Sealed className="wrap h-rig">
          <div className="h-rig-head">
            <h2 className="head">The bar was a {pct(verdict.min_gain)} gain. The patch gained {pct(verdict.gain)}.</h2>
            <Status kind={verdict.verdict}>{String(verdict.verdict).toUpperCase()}</Status>
          </div>
          <LatencyRig />
        </Sealed>
      </section>

      <section className="band on-glass"><div className="wrap"><Contract /></div></section>

      <section className="band on-petrol">
        <div className="wrap h-cell">
          <h2 className="title rise">Grade the patch as if it wants to cheat.</h2>
          <GradingCell />
          <a className="arrow-link" href="/threat-model/">What we protect, and what we don’t yet <span aria-hidden="true">→</span></a>
        </div>
      </section>

      <section className="band on-glass">
        <div className="wrap h-state">
          <div>
            <h2 className="head"><Status kind="built">Built today</Status></h2>
            <ul className="h-solid">{BUILT.map((t) => <li key={t}>{t}</li>)}</ul>
          </div>
          <div>
            <h2 className="head"><Status kind="planned">Planned</Status></h2>
            <ul className="h-outline">{PLANNED.map((t) => <li key={t}>{t}</li>)}</ul>
          </div>
          <a className="arrow-link" href="/decisions/">Why it is built this way: decisions <span aria-hidden="true">→</span></a>
        </div>
      </section>
    </Shell>
  );
}
