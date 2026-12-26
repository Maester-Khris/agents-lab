import { useEffect, useRef, useState } from 'react';
import Sealed from './Sealed.jsx';
import Status from './Status.jsx';
import { at, graded, grading, lanes, total, tracks, verdict } from '../lib/timeline.js';
import { duration, ms, pct, usd } from '../lib/format.js';
import { reducedMotion, useInView } from '../lib/hooks.js';
import { shortDate } from '../lib/words.js';
import run from '../data/run.json';
import task from '../data/task.json';
import './Replay.css';

const SPEED = 8;
const place = (s) => ({ left: `${(s.start / total) * 100}%`, width: `max(2px, ${((s.end - s.start) / total) * 100}%)` });
const kindOf = (s) => (s.kind === 'model' ? 'Model call' : `Tool · ${s.tool}`);

function Strips() {
  return tracks.map((t, i) => (
    <div key={t.name} className="rp-strip" style={{ gridRow: i + 1 }}>
      {t.steps.map((s) => <i key={s.seq} className={`rp-${s.kind}`} style={place(s)} />)}
    </div>
  )).concat(
    <div key="grading" className="rp-strip" style={{ gridRow: tracks.length + 1 }}><i className="rp-grade" style={place(grading)} /></div>,
  );
}

function Tank({ label, value, max, text }) {
  return (
    <div className="rp-tank">
      <span className="rp-tank-label">{label}</span>
      <span className="rp-tank-text num">{text}</span>
      <span className="rp-tank-bar"><i style={{ transform: `scaleX(${Math.min(1, value / max)})` }} /></span>
    </div>
  );
}

export default function Replay() {
  // Starts at the end, so the page is complete before (or without) a replay.
  const [t, setT] = useState(total);
  const [playing, setPlaying] = useState(false);
  const [ref, inView] = useInView({ threshold: 0.35 });
  const auto = useRef(false);

  useEffect(() => {
    if (inView && !auto.current && !reducedMotion()) { auto.current = true; setT(0); setPlaying(true); }
  }, [inView]);

  useEffect(() => {
    if (!playing) return undefined;
    let raf; let last = performance.now();
    const tick = (now) => {
      const dt = Math.min(100, now - last) / 1000; last = now;
      setT((v) => Math.min(total, v + dt * SPEED));
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing]);
  useEffect(() => { if (t >= total) setPlaying(false); }, [t]);

  const now = at(t);
  const caps = run.caps ?? {};
  const toggle = () => { if (!playing && t >= total) setT(0); setPlaying(!playing); };

  return (
    <div className="rp on-petrol" ref={ref} style={{ '--t': t / total }}>
      <div className="rp-head">
        <button type="button" className="rp-play" onClick={toggle} aria-label={playing ? 'Pause the replay' : 'Play the replay'}>
          <svg viewBox="0 0 20 20" aria-hidden="true">{playing ? <path d="M5 3h3.6v14H5zM11.4 3H15v14h-3.6z" /> : <path d="M5 2.6 17 10 5 17.4z" />}</svg>
        </button>
        <div>
          <p className="rp-name">{run.label} <span className="mute">recorded {shortDate(run.date)}</span></p>
          <p className="mute small">Task pack <code>{task.name}</code></p>
        </div>
        <p className="rp-clock num"><b>{duration(t)}</b><span className="mute"> of {duration(total)}, at {SPEED}× speed</span></p>
      </div>

      <div className="rp-tracks">
        <ol className="rp-names">
          {tracks.map((l, i) => <li key={l.name}><b>Lane {i + 1}</b><span>{l.name}</span></li>)}
          <li><b>Verifier</b><span>hidden check</span></li>
        </ol>
        <div className="rp-field">
          <div className="rp-layer rp-later" aria-hidden="true"><Strips /></div>
          <div className="rp-layer rp-done" aria-hidden="true"><Strips /></div>
          <span className="rp-head-line" aria-hidden="true" />
          <input type="range" min="0" max={total} step="0.1" value={t} aria-label="Position in the run"
            aria-valuetext={`${duration(t)} of ${duration(total)}`} onChange={(e) => { setPlaying(false); setT(Number(e.target.value)); }} />
        </div>
      </div>

      <div className="rp-now">
        {now.step ? (
          <>
            <span className={`rp-kind rp-kind-${now.step.kind}`}>{kindOf(now.step)}</span>
            <code>{now.step.detail}</code>
          </>
        ) : (
          <>
            <span className="rp-kind rp-kind-grade">Verifier</span>
            <span>{now.phase === 'done'
              ? `Graded lane ${graded?.name}. Original and patched code each ran three times, alternately.`
              : `The agents have stopped. Lane ${graded?.name}’s patch goes to the hidden check.`}</span>
          </>
        )}
      </div>

      <div className="rp-foot">
        <div className="rp-tanks">
          <Tank label="Model calls" value={now.calls} max={caps.max_model_calls} text={`${now.calls} of ${caps.max_model_calls}`} />
          <Tank label="Counted cost" value={now.spent} max={caps.max_micro_usd} text={`${usd(now.spent)} of ${usd(caps.max_micro_usd)}`} />
          <Tank label="Time" value={t} max={(task.caps?.minutes ?? 60) * 60} text={`${duration(t)} of ${task.caps?.minutes} min`} />
        </div>
        <Sealed className="rp-verdict" closed={now.phase !== 'done'} note={now.phase === 'done' ? undefined : 'Sealed until the agents stop'}>
          <a href="/verdict/">
            <Status kind={verdict.verdict}>{String(verdict.verdict).toUpperCase()}</Status>
            <strong className="num">{ms(Math.round(verdict.baseline_ms), 0)} → {ms(Math.round(verdict.candidate_ms), 0)}</strong>
            <span>p95 latency. Gain {pct(verdict.gain)}, required {pct(verdict.min_gain)}</span>
          </a>
        </Sealed>
      </div>
      <p className="vh">{lanes.length} lanes, {run.totals?.model_calls} of {caps.max_model_calls} model calls, counted cost {usd(run.totals?.spent_micro_usd)} of {usd(caps.max_micro_usd)}.</p>
    </div>
  );
}
