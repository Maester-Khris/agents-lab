import { useEffect, useRef, useState, useSyncExternalStore } from 'react';

// Which side of the glass the visitor is on: 'you' (everything) or 'agent' (sealed parts are unreadable).
const KEY = 'agent-lab-view';
const listeners = new Set();
let view = 'you';
export function setView(next) {
  view = next;
  document.documentElement.dataset.view = next;
  try { sessionStorage.setItem(KEY, next); } catch { /* storage may be blocked; the switch still works on this page */ }
  listeners.forEach((l) => l());
}
export function restoreView() {
  try { if (sessionStorage.getItem(KEY) === 'agent') setView('agent'); } catch { /* same */ }
}
export function useView() {
  return useSyncExternalStore((l) => { listeners.add(l); return () => listeners.delete(l); }, () => view, () => 'you');
}

export const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

export function useInView(options) {
  const ref = useRef(null);
  const [inView, set] = useState(false);
  useEffect(() => {
    const io = new IntersectionObserver(([e]) => set(e.isIntersecting), options);
    io.observe(ref.current);
    return () => io.disconnect();
  }, []);
  return [ref, inView];
}
