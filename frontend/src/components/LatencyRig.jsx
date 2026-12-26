import { useEffect, useRef, useState } from 'react';
import { ms } from '../lib/format.js';
import { reducedMotion, useInView, useView } from '../lib/hooks.js';
import { verdict } from '../lib/timeline.js';
import Sealed from './Sealed.jsx';
import './LatencyRig.css';

const REPEATS = 3;
const GAP = 420;
const sleep = (t) => new Promise((r) => { setTimeout(r, t); });

// The two recorded p95 values, played back at true speed, in the order the verifier ran them: A B A B A B.
export default function LatencyRig() {
  const { baseline_ms: before, candidate_ms: after } = verdict;
  const agent = useView() === 'agent';
  const [ref, inView] = useInView({ threshold: 0.6 });
  const pulses = useRef({});
  const [turn, setTurn] = useState(-1);
  const busy = useRef(false);
  const auto = useRef(false);

  async function play() {
    if (busy.current || agent) return; // the pulse would give the sealed times away
    busy.current = true;
    for (let i = 0; i < REPEATS * 2; i += 1) {
      const id = i % 2 ? 'after' : 'before';
      setTurn(i);
      const el = pulses.current[id];
      const time = id === 'after' ? after : before;
      await el?.animate([{ left: '0%', opacity: 1 }, { left: '100%', opacity: 1 }], { duration: time, easing: 'linear' }).finished.catch(() => {});
      await sleep(GAP);
    }
    setTurn(-1);
    busy.current = false;
  }
  useEffect(() => { if (inView && !agent && !auto.current && !reducedMotion()) { auto.current = true; play(); } }, [inView, agent]);

  const rows = [['before', 'Original code', before], ['after', 'Patched code', after]];
  return (
    <div className="rig" ref={ref}>
      {rows.map(([id, label, value]) => (
        <div key={id} className={`rig-row rig-${id} ${turn >= 0 && (turn % 2 ? 'after' : 'before') === id ? 'is-on' : ''}`} style={{ '--share': value / before }}>
          <p className="rig-label">{label} <span className="mute">p95 latency</span></p>
          <Sealed className="rig-value">
            <div className="rig-line">
              <div className="rig-track" aria-hidden="true"><div className="rig-bar"><i ref={(el) => { pulses.current[id] = el; }} /></div></div>
              <p className="rig-num">{Math.round(value)}<small> ms</small></p>
            </div>
          </Sealed>
        </div>
      ))}
      <div className="rig-foot">
        <button type="button" className="btn btn-line" disabled={agent} onClick={play}>Play it in real time</button>
        <p className="small mute">Each pulse takes the recorded p95 latency: <Sealed as="span">{ms(before)}, then {ms(after)}.</Sealed> The verifier alternated them the same way, three times each, after the agents finished.</p>
      </div>
    </div>
  );
}
