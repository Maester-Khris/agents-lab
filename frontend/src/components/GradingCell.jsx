import { useState } from 'react';
import { Icon } from './Status.jsx';
import './GradingCell.css';

const MODES = {
  apart: {
    label: 'Task starts a service',
    text: 'The service does not see the check’s folder or processes, the check does not see the repo, and they talk over a loopback address of their own.',
    seen: 'Checked in the job by a self-check on 26 Dec 2026. No paid run has used it yet.',
    kind: 'built',
  },
  shared: {
    label: 'Any other task',
    text: 'The patched code still runs in one sandbox with the hidden check, which it can read and so pass without being better. The verdict records that the sandbox was shared.',
    seen: 'A known gap, shown by a test. The recorded run on this site was graded this way.',
    kind: 'limit',
  },
};

export default function GradingCell() {
  const [mode, setMode] = useState('apart');
  const m = MODES[mode];
  return (
    <div className={`gc gc-${mode}`}>
      <div className="gc-tabs" role="group" aria-label="Kind of task">
        {Object.entries(MODES).map(([id, { label }]) => <button key={id} type="button" aria-pressed={mode === id} onClick={() => setMode(id)}>{label}</button>)}
      </div>
      <div className="gc-stage" aria-hidden="true">
        <span className="gc-outer">Sandbox, no network</span>
        <div className="gc-cell gc-code"><em>{mode === 'apart' ? 'Cannot see the check’s folder or its processes' : 'Can read the check'}</em><b>{mode === 'apart' ? 'Patched service' : 'Patched code'}</b><span>the repo, with the patch</span></div>
        <div className="gc-wall"><i /></div>
        <div className="gc-cell gc-check"><em>{mode === 'apart' ? 'Cannot see the repo. Must treat every answer as untrusted' : 'Shares its files with the code it grades'}</em><b>Hidden check</b><span>the pack’s hidden folder</span></div>
        <span className="gc-link">{mode === 'apart' ? 'loopback only' : 'same files, same processes'}</span>
      </div>
      <p className="gc-rule">For a task that starts a service, the patched service and the hidden check run in separate sandboxes. Other tasks still share one.</p>
      <div className="gc-text" aria-live="polite">
        <p className="lead">{m.text}</p>
        <p className={`gc-seen gc-seen-${m.kind}`}><Icon kind={m.kind} />{m.seen}</p>
      </div>
    </div>
  );
}
