import { useView } from '../lib/hooks.js';
import './Sealed.css';

// Anything the agents are never shown goes in here. In "Agent" view it stands behind fluted glass.
export default function Sealed({ as: Tag = 'div', className = '', closed = false, note = 'Behind the glass. Agents never see this.', children }) {
  const agent = useView() === 'agent' || closed;
  const Inner = Tag === 'span' ? 'span' : 'div'; // keeps inline seals valid inside a line of text
  return (
    <Tag className={`sealed ${agent ? 'is-sealed' : ''} ${className}`.trim()}>
      <Inner className="sealed-in" aria-hidden={agent || undefined} inert={agent}>{children}</Inner>
      <Inner className="sealed-pane" aria-hidden="true" />
      {agent && note ? <p className="sealed-note">{note}</p> : null}
    </Tag>
  );
}
