import Shell from '../components/Shell.jsx';
import GradingCell from '../components/GradingCell.jsx';
import { Icon } from '../components/Status.jsx';
import site from '../../site.config.js';
import './ThreatModel.css';

const HOLDS = [
  ['While agents work', 'In a local or Cloud Run run, their commands run without the hidden check, without the host’s environment and without network. A test plants instructions in a repo’s README and has a scripted stand-in model follow them: it could not read the check or a planted secret, send anything out, or get a change to a protected test into its patch. It does not show whether a real model would follow the instructions, and it does not cover the minikube path, where the agents’ pod has network access and may hold an optional search key.'],
  ['While a patch is graded', 'For a task that starts a service, the service and the check are apart. In the same test, a patch that tries to read the check’s answers gains nothing, and the run ends failed.'],
  ['The kernel’s keyrings', 'Closed to the agents’ commands and to patched code by a seccomp filter. Tested with throwaway keys on an x86_64 developer machine. The aarch64 numbers have never run.'],
  ['Before any model call', 'In a Cloud Run job, a self-check probes the agents’ sandbox and the grading ones. The job starts no run if it reports a problem. It passed on 26 Dec 2026; no paid run has used the separate grading yet.'],
];
const GAPS = [
  'A pack that starts no service runs the patched code in one sandbox with the hidden check, which it can read and so pass without being better.',
  'Only bwrap separates candidate code from the job’s identity and model key, which are in the same container. Google does not document bwrap as supported in a Cloud Run job.',
  'Nothing limits memory or process count.',
  'The repo’s own tests run patched code, so a hostile patch can fool them, including the example’s flush and restart tests.',
  'The patched service sees every benchmark request and could treat them specially.',
  'A patch that tries to cheat, fails, and is really faster still passes.',
  'The sandbox of the minikube director’s CLI gets the keyring filter, but can still read the names of keys on the host, though not what they hold. The filter has not been tried with the real CLI.',
];
const PROBES = [
  ['Can a job with blocked egress reach anything?', 'No. Not the internet by name or address, nor the Google APIs. Whether names can leak data through DNS lookups was not tested. The deployed job does not block egress; only bwrap takes the network from candidate code.', '22 Dec'],
  ['Does an identity with no roles still get a token?', 'Yes. Listing buckets, jobs, secrets and databases with it was refused.', '22 Dec'],
  ['Does bwrap start inside a Cloud Run job?', 'Yes, with all namespaces, as root and as an unprivileged user.', '24 Dec'],
  ['Can a Cloud Run sandbox read the job’s files?', 'With its own image, no. Without one it could. No run uses a Cloud Run sandbox yet.', '24 Dec'],
  ['Can two sandboxes nest and share only a loopback?', 'Yes. Each saw its own folder and processes, and the serving one reached neither the internet nor the metadata address.', '25 Dec'],
];

export default function ThreatModel() {
  return (
    <Shell active="threat">
      <section className="on-petrol on-deep">
        <div className="wrap page-top tm-top">
          <h1 className="display">Repos, model output and patches are not trusted.</h1>
          <div className="tm-sub"><p className="lead">The aim is to protect the hidden check, the verdict, the model key and the host.</p><p className="lead">The protection is partial. The known gaps are on this page, at the same size as the rest.</p></div>
        </div>
      </section>
      <section className="band on-petrol"><div className="wrap"><GradingCell /></div></section>
      <section className="band on-glass">
        <div className="wrap tm-both">
          <div className="tm-holds">
            <h2 className="title">What holds</h2>
            <ul className="rows">{HOLDS.map(([t, d]) => <li key={t} className="icon-row"><Icon kind="built" /><div><h3 className="head">{t}</h3><p>{d}</p></div></li>)}</ul>
          </div>
          <div className="tm-gaps">
            <h2 className="title">What gets past it</h2>
            <ul className="rows">{GAPS.map((g) => <li key={g} className="icon-row"><Icon kind="limit" /><p>{g}</p></li>)}</ul>
          </div>
        </div>
      </section>
      <section className="band on-petrol">
        <div className="wrap tm-probes">
          <h2 className="title">Tried before trusted.</h2>
          <p className="lead mute">Short jobs in one region, one probe each. They show what can work, not how reliably.</p>
          <dl>{PROBES.map(([q, a, d]) => <div key={q}><dt>{q}</dt><dd>{a}</dd><dd className="mute">{d}</dd></div>)}</dl>
          <div className="actions"><a className="btn" href="/decisions/">See the decisions</a><a className="btn btn-line" href={`${site.repoUrl}#threat-model`}>Threat model on GitHub</a></div>
        </div>
      </section>
    </Shell>
  );
}
