import { useEffect, useRef } from 'react';
import { pct } from '../lib/format.js';
import { DIRECTION, METRIC } from '../lib/words.js';
import { reducedMotion, useView } from '../lib/hooks.js';
import { graded, lanes } from '../lib/timeline.js';
import site from '../../site.config.js';
import run from '../data/run.json';
import task from '../data/task.json';
import './Walk.css';

const clamp = (x) => Math.min(1, Math.max(0, x));
// How visible a stage is at progress p, given where it fades in and out.
const windowed = (p, a, b, c, d) => clamp((p - a) / (b - a)) * (1 - clamp((p - c) / (d - c)));

export default function Walk() {
  const section = useRef(null);
  const canvas = useRef(null);
  const agent = useView() === 'agent';
  const agentRef = useRef(false);
  const sync = useRef(() => {});

  useEffect(() => { agentRef.current = agent; sync.current(); }, [agent]);

  useEffect(() => {
    const still = reducedMotion();
    let scene; let gone = false; let visible = true;
    const el = section.current;
    const stages = [...el.querySelectorAll('.walk-stage')];

    const read = () => {
      const room = el.offsetHeight - el.firstElementChild.offsetHeight;
      const p = room > 0 ? clamp(-el.getBoundingClientRect().top / room) : 0;
      if (still) return 0;
      const show = [windowed(p, -1, -0.9, 0.1, 0.2), windowed(p, 0.26, 0.35, 0.55, 0.64), windowed(p, 0.7, 0.8, 2, 3)];
      stages.forEach((s, i) => {
        s.style.opacity = show[i];
        s.style.visibility = show[i] < 0.02 ? 'hidden' : 'visible';
        s.style.transform = `translateY(${(1 - show[i]) * (i && p < [0, 0.45, 0.8][i] ? 40 : -40)}px)`;
      });
      // An agent cannot walk round the wall.
      const q = clamp((p - 0.06) / 0.76);
      return agentRef.current ? Math.min(q, 0.16) : q;
    };
    const onScroll = () => { const q = read(); if (!still) scene?.setProgress(q); };
    const onSize = () => {
      if (!scene) return;
      const { clientWidth: w, clientHeight: h } = canvas.current;
      scene.resize(w, h, Math.min(window.devicePixelRatio || 1, w < 700 ? 1.5 : 1.75));
      if (still) scene.still(0);
    };
    const run_ = () => { if (!scene || still) return; if (visible && !document.hidden) scene.start(); else scene.stop(); };
    const onMove = (e) => scene?.setPointer((e.clientX / window.innerWidth) * 2 - 1, (e.clientY / window.innerHeight) * 2 - 1);
    const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting; run_(); });
    io.observe(el);
    sync.current = onScroll;

    import('../scene/glass.js').then(({ createGlassScene }) => {
      if (gone) return;
      try { scene = createGlassScene(canvas.current, { sparks: run.totals?.model_calls ?? 20, lanes: lanes.length }); } catch { return; } // no WebGL: the CSS wall stays
      onSize(); onScroll(); run_();
      canvas.current.classList.add('is-live');
    });
    read();
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onSize);
    document.addEventListener('visibilitychange', run_);
    if (!still && window.matchMedia('(hover: hover)').matches) window.addEventListener('pointermove', onMove, { passive: true });
    return () => {
      gone = true; io.disconnect(); scene?.dispose();
      window.removeEventListener('scroll', onScroll); window.removeEventListener('resize', onSize);
      document.removeEventListener('visibilitychange', run_); window.removeEventListener('pointermove', onMove);
    };
  }, []);

  const check = task.check ?? {};
  return (
    <section className="walk on-petrol" ref={section}>
      <div className="walk-pin">
        <div className="walk-poster" aria-hidden="true" />
        <canvas ref={canvas} aria-hidden="true" />
        <div className="walk-shade" aria-hidden="true" />

        <div className="walk-stage walk-1">
          <h1 className="display">The agents don’t grade their own work.</h1>
          <p className="lead">Agent Lab runs research agents on your code under hard caps, then grades the result with a check they are never shown.</p>
          <div className="actions">
            <a className="btn" href="/run/">See an example run</a>
            <a className="btn btn-line" href={site.repoUrl}>View source on GitHub</a>
          </div>
          <p className="walk-early small">Early build · runs locally or on Cloud Run</p>
        </div>

        <div className="walk-stage walk-2">
          <div>
            <h2 className="title">Their side</h2>
            <p className="lead">The goal, the repo, a dev check they may run. {lanes.length} lanes, one after another, in a sandbox with no network. (Local and Cloud Run runs; in minikube the agents’ pod has some network.)</p>
          </div>
          <div>
            <h2 className="title">{agent ? 'The other side' : 'This side'}</h2>
            <p className="lead">The final check. It is never mounted where the agents work, and the documents they read never contain its command.</p>
          </div>
        </div>

        <div className="walk-stage walk-3">
          {agent ? (
            <>
              <h2 className="title">You can’t walk round it.</h2>
              <p className="lead">They are never shown what the check runs or the bar it sets. Switch to “You” to see the other side.</p>
            </>
          ) : (
            <>
              <h2 className="title">What they never saw.</h2>
              <dl className="walk-facts">
                <div><dt>Measures</dt><dd>{METRIC[check.metric] ?? check.metric}, {DIRECTION[check.direction]}</dd></div>
                <div><dt>Must gain</dt><dd>At least {pct(check.min_gain)}</dd></div>
                <div><dt>Then says</dt><dd>Pass or fail, on lane {graded?.name}’s patch</dd></div>
              </dl>
              <p className="small walk-note">In a minikube run, agents are told the metric and the direction, not the bar.</p>
              <a className="arrow-link" href="/verdict/">Read the verdict <span aria-hidden="true">→</span></a>
            </>
          )}
        </div>
      </div>
    </section>
  );
}
