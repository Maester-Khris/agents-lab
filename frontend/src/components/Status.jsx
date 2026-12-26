// Status is always an icon and a word, never colour alone.
const ICONS = {
  pass: <path d="M3 8.6 6.6 12 13 4.4" />,
  built: <path d="M3 8.6 6.6 12 13 4.4" />,
  fail: <path d="M4 4l8 8M12 4l-8 8" />,
  planned: <circle cx="8" cy="8" r="5.6" strokeDasharray="2.6 2.4" />,
  rule: <path d="M8 2.4v7M8 12.6v.2" />,
  limit: <path d="M8 2.8 14 13H2zM8 6.8v2.6" />,
};
const WORDS = { pass: 'Pass', fail: 'Fail', built: 'Built', planned: 'Planned', rule: 'Rule' };

export function Icon({ kind }) {
  return (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {ICONS[kind]}
    </svg>
  );
}

export default function Status({ kind, children }) {
  return <span className={`status status-${kind}`}><Icon kind={kind} />{children ?? WORDS[kind]}</span>;
}
