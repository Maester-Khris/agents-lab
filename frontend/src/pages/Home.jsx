import Shell from '../components/Shell.jsx';
import Walk from '../components/Walk.jsx';
import Replay from '../components/Replay.jsx';
import LatencyRig from '../components/LatencyRig.jsx';
import Contract from '../components/Contract.jsx';
import GradingCell from '../components/GradingCell.jsx';
import Sealed from '../components/Sealed.jsx';
import Status, { Icon } from '../components/Status.jsx';
import { pct } from '../lib/format.js';
import { grading, verdict } from '../lib/timeline.js';
import { PROVES } from '../lib/words.js';
import './Home.css';

const BUILT = ['Task packs', 'Director and researchers, locally or in a Cloud Run job', 'Caps', 'Event log, in memory or Firestore', 'Dev check', 'Final verdict', 'Grading apart from the hidden check, for tasks that start a service'];
const PLANNED = ['Sandbox image per task', 'Memory limits for patched code', 'Resuming a Cloud Run job', 'Tracing', 'Budget halt', 'CI'];

export default function Home() {
  return (
    <Shell>
      <Walk />

      <section className="band on-glass">
        <div className="wrap h-stack">
          <div className="split h-intro">
            <h2 className="title">Watch a whole run.</h2>
            <div>
              <p className="lead">This is the record of one real run, not a mock-up. Every block is a model call or a tool call, at its recorded length. Drag across it to read any moment.</p>
              <p className="small mute">The record on this site keeps how long each call took, not when it started, so calls are laid end to end. The verifier’s {grading.seconds.toFixed(0)} s are recorded too.</p>
            </div>
          </div>
          <Replay />
          <p className="small mute h-note">One run on an example task, a chat service with a blocking problem. Free model, graded before the service and the hidden check were separated. {PROVES} <a href="/run/">See every step of this run</a></p>
        </div>
      </section>

      <section className="band on-paper">
        <div className="wrap split">
          <div className="h-gain">
            <h2 className="title">The bar was a <Sealed as="span">{pct(verdict.min_gain)}</Sealed> gain. The patch gained <Sealed as="span">{pct(verdict.gain)}.</Sealed></h2>
            <p><span className="mute">Verdict</span> <Sealed as="span"><Status kind={verdict.verdict}>{String(verdict.verdict).toUpperCase()}</Status></Sealed></p>
          </div>
          <LatencyRig />
        </div>
      </section>

      <section className="band on-glass"><div className="wrap"><Contract /></div></section>

      <section className="band on-petrol">
        <div className="wrap h-stack">
          <h2 className="title">Grade the patch as if it wants to cheat.</h2>
          <GradingCell />
          <a className="arrow-link" href="/threat-model/">What we protect, and what we don’t yet <span aria-hidden="true">→</span></a>
        </div>
      </section>

      <section className="band on-glass">
        <div className="wrap split">
          <div className="h-state-head">
            <h2 className="title">What is built, and what is not yet.</h2>
            <a className="arrow-link" href="/decisions/">Why it is built this way: decisions <span aria-hidden="true">→</span></a>
          </div>
          <div className="h-state">
            {[['built', 'Built today', BUILT], ['planned', 'Planned', PLANNED]].map(([kind, title, items]) => (
              <section key={kind} className={`h-${kind}`}>
                <h3 className="head"><Status kind={kind}>{title}</Status><span className="mute num">{items.length}</span></h3>
                <ul>{items.map((t) => <li key={t}><Icon kind={kind} />{t}</li>)}</ul>
              </section>
            ))}
          </div>
        </div>
      </section>
    </Shell>
  );
}
