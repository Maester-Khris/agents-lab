import { useView } from '../lib/hooks.js';
import './Sealed.css';

// For the final check and its results. The agents never get its command or the bar; a minikube run does tell them the metric and
// the direction. In "Agent" view a plate of ribbed glass, the size of what it hides, stands in front.
// Seal values and leave their labels outside, so the page still reads.
export default function Sealed({ as: Tag = 'div', className = '', closed = false, note = null, children }) {
  const agent = useView() === 'agent' || closed;
  const Inner = Tag === 'span' ? 'span' : 'div'; // keeps inline seals valid inside a line of text
  return (
    <Tag className={`sealed ${agent ? 'is-sealed' : ''} ${className}`.trim()}>
      <Inner className="sealed-in" aria-hidden={agent || undefined} inert={agent}>{children}</Inner>
      <Inner className="sealed-pane" aria-hidden="true">{agent && note ? <span>{note}</span> : null}</Inner>
      {agent ? <span className="vh">Sealed in Agent view.</span> : null}
    </Tag>
  );
}
