import { useEffect, useRef, useState } from 'react';
import { ms } from '../lib/format.js';
import { reducedMotion, useInView } from '../lib/hooks.js';
import { verdict } from '../lib/timeline.js';
import './LatencyRig.css';

const REPEATS = 3;
const GAP = 420;
const sleep = (t) => new Promise((r) => { setTimeout(r, t); });

// The two recorded p95 values, played back at true speed, in the order the verifier ran them: A B A B A B.
export default function LatencyRig() {
  const { baseline_ms: before, candidate_ms: after } = verdict;
  const [ref, inView] = useInView({ threshold: 0.6 });
  const pulses = useRef({});
  const [turn, setTurn] = useState(-1);
  const busy = useRef(false);
  const auto = useRef(false);

  async function play() {
    if (busy.current) return;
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
  useEffect(() => { if (inView && !auto.current && !reducedMotion()) { auto.current = true; play(); } }, [inView]);

  const rows = [['before', 'Original code', before], ['after', 'Patched code', after]];
  return (
    <div className="rig" ref={ref}>
      {rows.map(([id, label, value]) => (
        <div key={id} className={`rig-row rig-${id} ${turn >= 0 && (turn % 2 ? 'after' : 'before') === id ? 'is-on' : ''}`} style={{ '--share': value / before }}>
          <p className="rig-label">{label}</p>
          <p className="rig-num">{Math.round(value)}<small> ms</small></p>
          <div className="rig-bar" aria-hidden="true"><i ref={(el) => { pulses.current[id] = el; }} /></div>
        </div>
      ))}
      <div className="rig-foot">
        <button type="button" className="btn btn-line" onClick={play}>Play it in real time</button>
        <p className="small">Each pulse takes the recorded p95 latency: {ms(before)}, then {ms(after)}. The verifier alternated them the same way, three times each, after the agents finished.</p>
      </div>
    </div>
  );
}
