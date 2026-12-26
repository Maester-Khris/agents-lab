const DASH = '–';
const missing = (n) => n === null || n === undefined || Number.isNaN(Number(n));

export function ms(n, digits = 1) {
  return missing(n) ? DASH : `${Number(n).toFixed(digits)} ms`;
}

// microUsd is millionths of a dollar.
export function usd(microUsd, digits = 2) {
  return missing(microUsd) ? DASH : `$${(Number(microUsd) / 1e6).toFixed(digits)}`;
}

// fraction 0.83 -> "83%"
export function pct(fraction) {
  return missing(fraction) ? DASH : `${Math.round(Number(fraction) * 100)}%`;
}

export function kb(bytes) {
  return missing(bytes) ? DASH : `${(Number(bytes) / 1024).toFixed(1)} KB`;
}

// 139 -> "2 min 19 s"; 45 -> "45 s"
export function duration(seconds) {
  if (missing(seconds)) return DASH;
  const total = Math.round(Number(seconds));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return m > 0 ? `${m} min ${s} s` : `${s} s`;
}
