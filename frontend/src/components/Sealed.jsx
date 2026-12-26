import { useView } from '../lib/hooks.js';
import './Sealed.css';

// Anything the agents are never shown goes in here. In "Agent" view a plate of ribbed glass, the size of what it hides, stands in front.
// Seal values and leave their labels outside, so the page still reads.
export default function Sealed({ as: Tag = 'div', className = '', closed = false, note = null, children }) {
  const agent = useView() === 'agent' || closed;
  const Inner = Tag === 'span' ? 'span' : 'div'; // keeps inline seals valid inside a line of text
  return (
    <Tag className={`sealed ${agent ? 'is-sealed' : ''} ${className}`.trim()}>
      <Inner className="sealed-in" aria-hidden={agent || undefined} inert={agent}>{children}</Inner>
      <Inner className="sealed-pane" aria-hidden="true">{agent && note ? <span>{note}</span> : null}</Inner>
      {agent ? <span className="vh">Sealed: agents never see this.</span> : null}
    </Tag>
  );
}
