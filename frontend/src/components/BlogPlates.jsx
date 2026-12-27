// One flat picture per post for the index. Each draws the post's mechanism, not a mood. Orange is what it is about.
const INK = '#0a383d', PALE = '#b9d4d0', HOT = '#ff7a1f', WHITE = '#fcfdfd';
const CALLS = [10, 6, 21, 19, 20, 2, 36, 16, 20]; // model calls of the nine runs, in order (src/data/runs.json, docs/decisions.md)

const PLATES = {
  // Two sandboxes in a third, one line between them.
  'graded-apart': <>
    <rect x="60" y="45" width="360" height="180" rx="14" fill={INK} />
    <rect x="84" y="69" width="132" height="132" rx="6" fill={WHITE} />
    <rect x="264" y="69" width="132" height="132" rx="6" fill={HOT} />
    <path d="M216 135h48" stroke={WHITE} strokeWidth="6" />
  </>,
  // One bar per run, as long as its model calls. The marked one passed after dropping the flush.
  'nine-runs': <>{CALLS.map((n, i) => <rect key={i} x="60" y={37 + i * 22.5} width={n * 10} height="15" rx="2" fill={i === 2 ? HOT : INK} />)}</>,
  // A wall with two gaps.
  'two-doors': <>
    <rect x="142" y="37" width="196" height="196" fill="none" stroke={INK} strokeWidth="26" />
    <path d="M338 78v40M182 233h40" stroke="#e6f0ee" strokeWidth="28" />
    <path d="M312 98h96M202 207v52" stroke={HOT} strokeWidth="9" />
  </>,
  // Three reserves fit under the cap; the fourth would pass it.
  'stop-before-the-call': <>
    {[0, 1, 2].map((i) => <rect key={i} x={48 + i * 92} y="95" width="86" height="80" rx="4" fill={INK} />)}
    <rect x="325.5" y="96.5" width="83" height="77" rx="4" fill="none" stroke={INK} strokeWidth="3" strokeDasharray="8 7" />
    <path d="M354 48v174" stroke={HOT} strokeWidth="9" />
  </>,
  // Three calls done, one cut off. The second process reads three back and makes the fourth again.
  'killed-and-resumed': <>
    {[0, 1, 2].map((i) => <rect key={i} x={48 + i * 78} y="62" width="70" height="56" rx="4" fill={INK} />)}
    <path d="M286 62h34l-12 18 12 18-12 20h-22a4 4 0 0 1-4-4V66a4 4 0 0 1 4-4z" fill={HOT} />
    {[0, 1, 2].map((i) => <rect key={i} x={49.5 + i * 78} y="153.5" width="67" height="53" rx="4" fill="none" stroke={INK} strokeWidth="3" />)}
    {[3, 4].map((i) => <rect key={i} x={48 + i * 78} y="152" width="70" height="56" rx="4" fill={INK} />)}
  </>,
  // One box, two lines out, and a box inside it that reaches nothing.
  'one-job-two-permissions': <>
    <rect x="60" y="45" width="210" height="180" rx="14" fill={INK} />
    <rect x="86" y="118" width="118" height="82" rx="6" fill="none" stroke={PALE} strokeWidth="3" strokeDasharray="8 7" />
    <path d="M270 90h84M270 180h84" stroke={HOT} strokeWidth="9" />
    <circle cx="384" cy="90" r="30" fill={INK} /><circle cx="384" cy="180" r="30" fill={INK} />
  </>,
};

export default function Plate({ of }) {
  return <svg className="plate" viewBox="0 0 480 270" aria-hidden="true"><rect width="480" height="270" rx="10" fill="#e6f0ee" />{PLATES[of]}</svg>;
}
