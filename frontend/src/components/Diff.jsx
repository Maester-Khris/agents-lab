import './Diff.css';

const kind = (l) => (/^(diff|index|---|\+\+\+|\\)/.test(l) ? 'meta' : l.startsWith('@@') ? 'hunk' : l[0] === '+' ? 'add' : l[0] === '-' ? 'del' : 'same');
const WORD = { add: 'added', del: 'removed' };

export default function Diff({ text }) {
  if (!text) return <p>No diff recorded.</p>;
  return (
    <pre className="diff" tabIndex={0} aria-label="Diff of the submitted patch"><code>
      {text.replace(/\n$/, '').split('\n').map((l, i) => (
        // eslint-disable-next-line react/no-array-index-key
        <span key={i} className={`diff-${kind(l)}`}>{WORD[kind(l)] ? <span className="vh">{WORD[kind(l)]}: </span> : null}{l || ' '}{'\n'}</span>
      ))}
    </code></pre>
  );
}
