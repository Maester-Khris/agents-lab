import './ui.css';

// Pass and fail carry an icon and a word, never colour alone.
const ICONS = {
  pass: '✓',
  fail: '✕',
  error: '!',
  budget: '◔',
  planned: '○',
  neutral: '',
};

export function Badge({ tone = 'neutral', children }) {
  const icon = ICONS[tone] ?? '';
  return (
    <span className={`badge badge-${tone}`}>
      {icon ? (
        <span className="badge-icon" aria-hidden="true">
          {icon}
        </span>
      ) : null}
      {children}
    </span>
  );
}

export function Card({ title, children, className = '' }) {
  return (
    <section className={`card ${className}`.trim()}>
      {title ? <h2 className="card-title">{title}</h2> : null}
      {children}
    </section>
  );
}

// value and max are numbers; display is the text shown on the right (e.g. "20 / 20").
export function Meter({ label, value, max, display, tone = 'budget' }) {
  const ok = Number.isFinite(value) && Number.isFinite(max) && max > 0;
  const width = ok ? Math.min(100, Math.max(0, (value / max) * 100)) : 0;
  return (
    <div className="meter">
      <div className="meter-head">
        <span>{label}</span>
        <span className="meter-display">{display ?? '–'}</span>
      </div>
      <div
        className="meter-track"
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={ok ? max : 0}
        aria-valuenow={ok ? value : 0}
        aria-valuetext={display}
      >
        <div className={`meter-fill meter-${tone}`} style={{ width: `${width}%` }} />
      </div>
    </div>
  );
}
