export const METRIC = { p95_ms: 'p95 latency' };
export const DIRECTION = { down: 'lower is better', up: 'higher is better' };
export const CAP = { max_model_calls: 'model-call cap', max_micro_usd: 'cost cap', max_launches: 'launch cap', max_calls: 'call cap' };
export const PROVES = 'A pass proves only what the checks test.';

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export function shortDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? '');
  return m ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]}` : '–';
}
