import { useEffect, useRef, useState } from 'react';
import Shell from '../components/Shell.jsx';
import Sealed from '../components/Sealed.jsx';
import Status from '../components/Status.jsx';
import './HowItWorks.css';

// The steps are in run order, except the gate (Cap), which checks every call of the whole run.
const STEPS = [
  ['Pack', 'You write a task pack', [
    'One folder: a goal, a repo, the paths agents may not change, a dev check they can see and a final check they cannot. One to four lanes, each with a brief. Caps on time, runner requests and model calls.']],
  ['Brief', 'The lab writes what agents read', [
    'The documents the agents read are generated from the pack and never contain the final check’s command. Agents get a copy with no remote, so nothing can be pushed.',
    'Optional, off by default: the director’s model can write each lane’s brief from the goal. It is never shown the final check. It has not been in a paid run.']],
  ['Work', 'Researchers take their lanes', [
    'One lane after another. In a local or Cloud Run run their commands execute in a bwrap sandbox without network, without the host’s environment and without the hidden check. They may read, write, run and measure.']],
  ['Cap', 'Every call passes a gate, all run long', [
    'Caps cover time, runner requests, model calls and money. Spending is stopped in code, before each call. At its own model-call or token cap, a lane submits first. When a run cap stops it, only a patch it had already submitted is kept.']],
  ['Pick', 'The director chooses one patch', [
    'The director follows fixed rules. When there are several patches, its model picks which one is graded; if that call fails, a fixed rule picks. This pick is new and has not been in a paid run.']],
  ['Grade', 'The hidden check gives the verdict', [
    'The verdict runs from the saved patch, in a sandbox without network. When a task starts a service, the patched service and the check sit in two sandboxes. The answer is pass or fail (or the run ends in an error), with the metric, the gain and the bar.']],
];

const PLACES = [
  ['On your machine', 'One command runs the director, the researchers and the verifier in one process. The log is kept in memory by default, or in Firestore.', 'Agents’ commands have no network.'],
  ['As a Cloud Run job', 'One execution per run. Terraform sets up the job, its identity, the run records and one secret. A self-check probes the sandboxes first; the job starts no run if it finds a problem.', 'Agents’ commands have no network. Executing the job starts a paid model run.'],
  ['In a local minikube cluster', 'Agents work in a pod, and the pack’s hidden folder is never mounted in it. The verdict runs on the host, from the saved patch.', 'The pod has network access to the model gate, Redis, DNS and a short list of research hosts.'],
];

export default function HowItWorks() {
  const [on, setOn] = useState(0);
  const list = useRef(null);
  useEffect(() => {
    const io = new IntersectionObserver((es) => es.forEach((e) => e.isIntersecting && setOn(Number(e.target.dataset.i))), { rootMargin: '-45% 0px -50% 0px' });
    [...list.current.children].forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, []);
  return (
    <Shell active="how">
      <section className="hw on-petrol">
        <div className="wrap page-top hw-top"><h1 className="display">From a goal to a verdict in six steps.</h1></div>
        <div className="wrap hw-grid">
          <div className="hw-pin" aria-hidden="true">
            <div className="hw-stack">
              {STEPS.map(([name], i) => <i key={name} className={i === on ? 'is-on' : i < on ? 'is-done' : ''} style={{ '--z': STEPS.length - 1 - i }}><span>{name}</span></i>)}
            </div>
          </div>
          <ol className="hw-steps" ref={list}>
            {STEPS.map(([name, title, text], i) => (
              <li key={name} data-i={i} className={i === on ? 'is-on' : ''}>
                <p className="hw-n">{i + 1}<span className="mute"> {name}</span></p>
                <h2 className="title">{title}</h2>
                {text.map((t, k) => <p key={t} className={k ? 'mute' : 'lead'}>{t}</p>)}
              </li>
            ))}
          </ol>
        </div>
      </section>

      <section className="band on-glass">
        <div className="wrap">
          <h2 className="title">Three places it runs</h2>
          <ul className="hw-places">
            {PLACES.map(([name, text, net]) => <li key={name}><h3 className="head">{name}</h3><p>{text}</p><p className="mute">{net}</p></li>)}
          </ul>
        </div>
      </section>

      <section className="band on-petrol on-deep">
        <div className="wrap hw-resume">
          <h2 className="title">A killed Firestore run can go on, on the same machine.</h2>
          <div>
            <p className="lead">It goes on in the folder it started in. Finished calls are read back from the log, never repeated.</p>
            <pre className="hw-cmd"><code>python3 lab/cloud/run_local.py resume WORK_DIR</code></pre>
            <ul className="hw-fine">
              <li>The one call in flight at the kill runs again and counts again, so a provider may charge for it twice.</li>
              <li>Tested by killing the real program at four points, with a stand-in model provider and the Firestore emulator. Not with real Firestore or a real model.</li>
              <li><Status kind="planned">Planned: resuming a Cloud Run job.</Status> Today the lanes’ files go with the job.</li>
            </ul>
          </div>
        </div>
      </section>

      <section className="band on-glass">
        <div className="wrap hw-cloud">
          <h2 className="title">Two runs on Cloud Run <Sealed as="span">have passed</Sealed></h2>
          <div className="hw-table" role="region" aria-label="Runs on Cloud Run" tabIndex={0}>
            <table>
              <thead><tr><th scope="col">24 Dec 2026</th><th scope="col">p95 before</th><th scope="col">p95 after</th><th scope="col">Took</th><th scope="col">Model calls</th><th scope="col">Model spend, at the price ceiling</th></tr></thead>
              <tbody>
                <tr><th scope="row">First run</th><td><Sealed as="span">356 ms</Sealed></td><td><Sealed as="span">56 ms</Sealed></td><td>3 min 47 s</td><td>16</td><td>$0.023</td></tr>
                <tr><th scope="row">Second run</th><td><Sealed as="span">356 ms</Sealed></td><td><Sealed as="span">57 ms</Sealed></td><td>4 min 53 s</td><td>20</td><td>$0.029</td></tr>
              </tbody>
            </table>
          </div>
          <p>One example pack, two runs: this shows the path works end to end, not how often it passes. Both were graded the old way, with the patched code in one sandbox with the hidden check. Only the example pack has been run.</p>
          <div className="actions"><a className="btn" href="/run/">Open a recorded local run</a><a className="btn btn-line" href="/threat-model/">Read the threat model</a></div>
        </div>
      </section>
    </Shell>
  );
}
