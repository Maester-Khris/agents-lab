// Places every recorded event on one clock. The record holds durations, not start times, and the lanes ran one after
// another, so a start time here is the sum of the durations before it.
import run from '../data/run.json';

const events = run.events ?? [];
export const lanes = run.lanes ?? [];
export const verdict = run.verdict ?? {};
export const graded = lanes.find((l) => l.graded) ?? lanes.find((l) => l.name === run.graded_lane);

let clock = 0;
export const tracks = lanes.map((lane) => {
  const start = clock;
  const steps = events
    .filter((e) => e.actor === 'researcher' && e.lane === lane.name)
    .map((e) => {
      const step = { ...e, start: clock, end: clock + (e.seconds ?? 0) };
      clock = step.end;
      return step;
    });
  const launch = events.find((e) => e.kind === 'launch' && e.lane === lane.name);
  clock = Math.max(clock, start + (launch?.seconds ?? 0));
  return { ...lane, start, end: clock, steps, calls: steps.filter((s) => s.kind === 'model').length };
});

const last = events[events.length - 1];
export const grading = { start: clock, end: clock + (last?.seconds ?? 0), seconds: last?.seconds ?? 0 };
export const total = Math.max(run.duration_s ?? 0, grading.end);
export const steps = tracks.flatMap((t) => t.steps);

export function at(t) {
  const done = steps.filter((s) => s.start <= t);
  const model = done.filter((s) => s.kind === 'model');
  return {
    step: t >= grading.start ? null : done[done.length - 1] ?? steps[0],
    calls: model.length,
    spent: model.reduce((sum, s) => sum + (s.cost_micro_usd ?? 0), 0),
    phase: t >= grading.end ? 'done' : t >= grading.start ? 'grading' : 'working',
  };
}
