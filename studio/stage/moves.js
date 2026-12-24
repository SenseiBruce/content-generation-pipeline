// What the characters do. A move is a function (time, length of the scene) -> pose.
//
// Walking, running, sitting and the like are recorded moves from Quaternius' animation pack
// (at the end of this file). The football ones and a few gestures aren't in it, so they are
// written by hand. Such a pose says
// where the hips, hands and feet are, and stage.js bends the arms and legs to reach
// them (so a planted foot stays planted). Units:
//   p        hips, metres from standing       root  where the character has moved to
//   pr sp hd hips, spine, head turned by [forward, left, tilt] in radians
//   lh rh    wrist from the shoulder, in arm lengths: [outward, up, forward]
//   le re    which way the elbow points       lf rf ankle from standing: [outward, up, forward]
//   lfp rfp  foot pitch (heel up is +)        air   0 = feet belong to the ground, 1 = to the hips
//   lk rk    which way the knee points, [outward, up, forward]
//   fist     0 open hand .. 1 closed          ball  where the ball is, or null

const TAU = Math.PI * 2;
export const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
export const ease = (x) => { x = clamp(x); return x * x * (3 - 2 * x); };
const mix = (a, b, w) => Array.isArray(a) ? a.map((v, i) => v + (b[i] - v) * w) : a + (b - a) * w;

export const REST = {
  root: [0, 0, 0], p: [0, -0.012, 0], pr: [0, 0, 0], sp: [0, 0, 0], hd: [0, 0, 0],
  lh: [0.2, -0.93, 0.12], rh: [0.2, -0.93, 0.12], le: [0.35, 0, -1], re: [0.35, 0, -1],
  lf: [0.03, 0, 0.02], rf: [0.03, 0, -0.02], lfp: 0, rfp: 0,
  lk: [0.12, 0, 1], rk: [0.12, 0, 1], fist: 0.3, air: 0,
};

const pose = (over) => ({ ...REST, ...over });

function blend(a, b, w) {
  if (w <= 0) return a;
  if (w >= 1) return b;
  const out = {};
  for (const k of Object.keys(REST)) out[k] = mix(a[k], b[k], w);
  out.ball = b.ball ?? a.ball;
  return out;
}

// Keyframes [[time, value], ...]: smooth through every key, without overshoot at holds.
function keys(t, list) {
  if (t <= list[0][0]) return list[0][1];
  for (let i = 1; i < list.length; i++) {
    if (t > list[i][0]) continue;
    const [t0, a] = list[i - 1], [t1, b] = list[i];
    const h = t1 - t0, u = (t - t0) / h;
    const slope = (j, n) => {
      if (j <= 0 || j >= list.length - 1) return 0;
      const at = (m) => (n === null ? list[m][1] : list[m][1][n]);
      const d0 = (at(j) - at(j - 1)) / (list[j][0] - list[j - 1][0]);
      const d1 = (at(j + 1) - at(j)) / (list[j + 1][0] - list[j][0]);
      return d0 * d1 <= 0 ? 0 : (2 * d0 * d1) / (d0 + d1);
    };
    const one = (x, y, n) => {
      const u2 = u * u, u3 = u2 * u;
      return (2 * u3 - 3 * u2 + 1) * x + (u3 - 2 * u2 + u) * h * slope(i - 1, n)
        + (3 * u2 - 2 * u3) * y + (u3 - u2) * h * slope(i, n);
    };
    return Array.isArray(a) ? a.map((v, n) => one(v, b[n], n)) : one(a, b, null);
  }
  return list[list.length - 1][1];
}

const sway = (t, speed, phase = 0) =>
  Math.sin(t * speed + phase) * 0.6 + Math.sin(t * speed * 0.43 + phase * 2.1) * 0.4;

function breathe(p, t, amount = 1) {
  const b = Math.sin(t * 1.9) * 0.018 * amount;
  return { ...p, sp: [p.sp[0] - b, p.sp[1] + sway(t, 0.7) * 0.03 * amount, p.sp[2]],
    hd: [p.hd[0] + b * 0.6, p.hd[1] + sway(t, 0.9, 1) * 0.06 * amount, p.hd[2] + sway(t, 0.6, 2) * 0.02] };
}

// ── The run-up to a kick: the foot on the ground moves back exactly as fast as the body goes ──

function gait(t, g) {
  const speed = (2 * g.stride) / (g.stance * g.time);
  const phase = t / g.time;
  const foot = (ph) => {
    ph = ((ph % 1) + 1) % 1;
    if (ph < g.stance) {
      const u = ph / g.stance;
      return { z: g.stride * (1 - 2 * u), y: 0, pitch: u < 0.2 ? -g.heel * (1 - u / 0.2) : g.toe * ease((u - 0.6) / 0.4) };
    }
    const u = (ph - g.stance) / (1 - g.stance);
    const z = g.stride * (2 * ease(u) - 1);
    return { z, y: g.lift * Math.sin(Math.PI * Math.pow(u, 0.75)), pitch: g.toe * (1 - ease(u / 0.6)) - g.heel * ease((u - 0.6) / 0.4) };
  };
  const l = foot(phase), r = foot(phase + 0.5);
  const s = Math.sin(TAU * phase + g.shift), c = Math.cos(TAU * 2 * phase + g.bobShift);
  const arm = (k) => [g.arm[0], g.arm[1] + (g.bent ? 0.3 * Math.max(k, 0) : 0), g.arm[2] + g.swing * k];
  return pose({
    root: [0, 0, speed * t],
    p: [0.018 * s, g.drop + g.bob * c, 0], pr: [g.lean * 0.4, -0.1 * g.twist * s, 0.03 * s],
    sp: [g.lean * 0.6, 0.22 * g.twist * s, -0.03 * s], hd: [-g.lean * 0.7, -0.12 * g.twist * s, 0],
    lh: arm(-s), rh: arm(s), le: [0.3, -0.25, -1], re: [0.3, -0.25, -1],
    lf: [-0.035, l.y, l.z], rf: [-0.035, r.y, r.z], lfp: l.pitch, rfp: r.pitch, fist: g.fist,
  });
}
const JOG = { time: 0.7, stance: 0.38, stride: 0.33, lift: 0.3, heel: 0.12, toe: 0.7, shift: 0.7, bobShift: 0.6,
  bob: 0.035, drop: -0.055, lean: 0.2, twist: 1.7, arm: [0.12, -0.5, 0.22], swing: 0.4, bent: true, fist: 0.8 };
const speedOf = (g) => (2 * g.stride) / (g.stance * g.time);

// ── A strike: run up, plant the left foot, swing the right one through the ball ──

export const STRIKE = 1.42;
function kick(t, dur, o) {
  const v = speedOf(JOG), plantAt = STRIKE - 0.3;
  const spot = v * plantAt + 0.36;             // where the standing foot lands
  const from = v * plantAt, rootZ = keys(t, [[0, 0], [plantAt, from], [STRIKE, spot - 0.02], [STRIKE + 0.45, spot + 0.24], [STRIKE + 0.9, spot + 0.28]]);
  // Cycle offset so the left foot is the one coming down at plantAt.
  const lead = JOG.time * (1 - ((plantAt / JOG.time) % 1));
  const running = gait(t + lead, JOG);
  running.root = [0, 0, t < plantAt ? v * t : rootZ];
  const s = t - STRIKE;
  const left = spot - rootZ;                   // stays put on the grass
  const swing = pose({
    root: [0, 0, rootZ],
    p: keys(s, [[-0.3, [0, -0.06, 0]], [0, [0.05, -0.05, -0.04]], [0.25, [0.04, -0.01, 0.02]], [0.8, [0, -0.02, 0]]]),
    pr: keys(s, [[-0.3, [0.05, -0.35, 0]], [0, [-0.12, 0.12, 0.1]], [0.22, [-0.2, 0.5, 0.08]], [0.9, [0.02, 0.1, 0]]]),
    sp: keys(s, [[-0.3, [-0.1, 0.35, 0]], [-0.12, [-0.16, 0.45, -0.05]], [0, [0.2, 0.0, -0.12]], [0.22, [0.3, -0.5, -0.05]], [0.9, [0.02, -0.08, 0]]]),
    hd: keys(s, [[-0.3, [0.3, 0, 0]], [0.05, [0.35, 0, 0]], [0.45, [-0.1, 0, 0]], [0.9, [-0.05, 0, 0]]]),
    lh: keys(s, [[-0.3, [0.85, 0.05, 0.1]], [0, [0.75, -0.1, 0.35]], [0.22, [0.1, -0.35, 0.75]], [0.9, [0.3, -0.85, 0.15]]]),
    rh: keys(s, [[-0.3, [0.45, -0.6, 0.35]], [0, [0.6, -0.55, -0.3]], [0.22, [0.7, -0.4, -0.45]], [0.9, [0.3, -0.85, 0.15]]]),
    lf: [0.02, 0, left], lfp: keys(s, [[0, 0], [0.25, 0.35], [0.6, 0]]),
    rf: keys(s, [[-0.3, [0.05, 0.22, -0.5]], [-0.12, [0.1, 0.52, -0.62]], [0, [-0.02, 0.05, 0.12]], [0.1, [-0.08, 0.3, 0.55]], [0.24, [-0.14, 0.72, 0.68]], [0.45, [-0.08, 0.3, 0.42]], [0.7, [0.04, 0, 0.2]], [1, [0.05, 0, 0.12]]]),
    rfp: keys(s, [[-0.3, 0.9], [0, 0.75], [0.24, 0.35], [0.7, 0]]), fist: 0.4,
  });
  let p = blend(running, swing, ease((t - plantAt + 0.12) / 0.16));
  p.root = [0, 0, rootZ];
  const at = [-0.1, 0.11, spot + 0.14];
  if (s < 0) p.ball = at;
  else {                                       // off the boot into the top corner
    const u = Math.min(s / 0.75, 1), goal = o.goal ?? [2.6, 1.75, spot + 15];
    p.ball = [at[0] + (goal[0] - at[0]) * u, at[1] + (goal[1] - at[1]) * u + Math.sin(Math.PI * u) * 0.9, at[2] + (goal[2] - at[2]) * u];
    if (s > 0.75) p.ball[1] = Math.max(0.11, goal[1] - 4.9 * (s - 0.75) ** 2);
  }
  // Then arms up: it went in.
  const joy = celebrate(Math.max(t - STRIKE - 0.95, 0), dur);
  joy.root = [0, 0, rootZ];
  joy.lf = [joy.lf[0], joy.lf[1], joy.lf[2] + left * 0.4];
  const done = blend(p, joy, ease((s - 0.95) / 0.35));
  done.ball = p.ball;
  return done;
}

// ── A keeper's dive to their left ──

export const DIVE = 0.75;
function save(t) {
  const s = t - DIVE;
  const hands = [[-0.75, [0.35, -0.45, 0.6]], [-0.15, [0.35, -0.5, 0.55]], [0.2, [-0.05, 0.88, 0.3]], [0.62, [-0.14, 0.92, 0.25]], [1.1, [-0.1, 0.8, 0.4]]];
  const p = pose({
    root: keys(s, [[-0.75, [0, 0, 0]], [-0.1, [0.02, 0, 0]], [0.12, [0.45, 0, 0]], [0.4, [1.35, 0, 0.05]], [0.62, [1.8, 0, 0.05]], [0.95, [2.02, 0, 0.05]]]),
    p: keys(s, [[-0.75, [0, -0.16, 0]], [-0.4, [0, -0.1, 0]], [-0.1, [0.06, -0.3, 0]], [0.12, [0.1, -0.16, 0]], [0.36, [0.1, -0.12, 0]], [0.62, [0.1, -0.62, 0]], [0.95, [0.1, -0.64, 0]]]),
    pr: keys(s, [[-0.1, [0.25, 0, 0]], [0.12, [0.1, 0, -0.7]], [0.36, [0, 0, -1.42]], [0.62, [0, 0.05, -1.62]], [1.1, [0.05, 0.1, -1.6]]]),
    sp: keys(s, [[-0.1, [0.35, 0, 0]], [0.12, [0.05, 0, -0.18]], [0.4, [-0.1, 0, 0.05]], [1.1, [0.15, 0, 0.1]]]),
    hd: keys(s, [[-0.1, [-0.35, 0, 0]], [0.3, [-0.2, 0, 0.2]], [1.1, [0, 0, 0.35]]]),
    lh: keys(s, hands), rh: keys(s, hands),
    lf: keys(s, [[-0.1, [0.17, 0, 0]], [0.36, [0.0, 0.06, -0.1]], [1.1, [0.02, 0.18, -0.05]]]),
    rf: keys(s, [[-0.1, [0.17, 0, 0]], [0.2, [0.1, 0.1, -0.15]], [0.36, [0.08, 0.3, -0.2]], [1.1, [0.05, 0.3, 0.12]]]),
    rfp: keys(s, [[0, 0], [0.2, 0.6]]), lfp: keys(s, [[0, 0], [0.2, 0.5]]),
    lk: [0.5, 0, 1], rk: [0.5, 0, 1], le: [0.8, -0.2, -0.6], re: [0.8, -0.2, -0.6],
    air: ease((s - 0.02) / 0.2), fist: 0,
  });
  if (s < -0.75 + 0.7) p.p[1] += Math.abs(Math.sin(t * 9)) * 0.03;
  // The shot meets the gloves at s = .36 and is pushed wide.
  const meet = [2.58, 0.95, 0.2], from = [-1.6, 0.11, 13];
  if (s < 0.36) {
    const u = clamp((s + 0.42) / 0.78);
    p.ball = [from[0] + (meet[0] - from[0]) * u, 0.11 + (meet[1] - 0.11) * u + Math.sin(Math.PI * u) * 0.35, from[2] + (meet[2] - from[2]) * u];
  } else {
    const u = s - 0.36, y = meet[1] + 1.8 * u - 4.9 * u * u;
    p.ball = [meet[0] + 4.2 * u, Math.max(0.11, y), meet[2] + 1.6 * u];
  }
  return p;
}

// ── On the spot ──

function stand(t) {
  const w = sway(t, 0.5) * 0.02;
  return breathe(pose({ p: [0.03 + w, -0.014, 0], pr: [0, 0.03, -0.03], sp: [0, -0.02, 0.05],
    lf: [0.04, 0, 0.03], rf: [0.06, 0, -0.05], lh: [0.2, -0.94, 0.1], rh: [0.22, -0.93, 0.08] }), t);
}

function talk(t) {
  const beat = (ph) => { const x = (t * 0.62 + ph) % 1; return ease(x / 0.3) - ease((x - 0.55) / 0.45); };
  const a = beat(0), b = beat(0.42);
  const p = stand(t);
  p.lh = mix([0.05, -0.5, 0.58], [0.42, -0.2, 0.66], a);
  p.rh = mix([0.05, -0.52, 0.56], [0.36, -0.12, 0.68], b);
  p.le = p.re = [0.7, -0.6, -0.6];
  p.hd = [p.hd[0] + 0.05 * Math.sin(t * 5.1) + 0.05 * a, p.hd[1] + 0.12 * (a - b), p.hd[2] + 0.05 * (b - a)];
  p.sp = [p.sp[0] + 0.03, p.sp[1] + 0.07 * (a - b), p.sp[2]];
  p.fist = 0.15;
  return p;
}

function think(t) {
  const p = stand(t);
  p.rh = [-0.23, 0.12 + 0.01 * sway(t, 1.3), 0.5]; p.re = [0.35, -1, 0.1];
  p.lh = [-0.42, -0.42, 0.5]; p.le = [0.6, -0.7, -0.3];
  p.hd = [0.1 + 0.05 * sway(t, 0.8), 0.18 * sway(t, 0.45), 0.08];
  p.fist = 0.75;
  return p;
}

function celebrate(t) {
  const beat = 0.78, x = (t % beat) / beat, hop = Math.floor(t / beat) < 3 || t % 5 > 3.2;
  const up = hop ? Math.max(0, Math.sin(Math.PI * clamp((x - 0.28) / 0.55))) : 0;
  const crouch = hop ? Math.max(0, Math.sin(Math.PI * clamp(x / 0.28))) + 0.8 * Math.max(0, Math.sin(Math.PI * clamp((x - 0.83) / 0.17))) : 0;
  const lift = up * 0.24, arms = ease(t / 0.35), shake = Math.sin(t * 13) * 0.05 * (hop ? 0.4 : 1);
  return blend(stand(t), pose({
    p: [0, -0.03 - 0.13 * crouch + lift, 0], pr: [0.12 * crouch, 0.1 * sway(t, 2), 0], sp: [-0.16 + 0.25 * crouch, 0.12 * sway(t, 2, 1), 0],
    hd: [-0.22 - 0.1 * up, 0.15 * sway(t, 1.6), 0],
    lh: [0.42 + shake, 0.8 - 0.2 * crouch, 0.12], rh: [0.42 - shake, 0.8 - 0.2 * crouch, 0.12], le: [1, -0.2, 0.2], re: [1, -0.2, 0.2],
    lf: [0.1, lift, 0.03 - 0.12 * up], rf: [0.1, lift, -0.03 - 0.2 * up], lfp: 0.55 * up, rfp: 0.6 * up, lk: [0.3, 0, 1], rk: [0.3, 0, 1], fist: 1,
  }), arms);
}

function skypoint(t) {
  const p = stand(t), up = ease((t - 0.15) / 0.8);
  p.lh = mix(p.lh, [0.16, 0.95, 0.16 + 0.02 * sway(t, 1.2)], up);
  p.rh = mix(p.rh, [0.16, 0.95, 0.18 + 0.02 * sway(t, 1.1, 1)], up);
  p.le = p.re = mix([0.35, 0, -1], [1, 0, 0.4], up);
  p.hd = [p.hd[0] - 0.55 * up, p.hd[1] * 0.4, 0];
  p.sp = [p.sp[0] - 0.14 * up, 0, 0];
  p.point = up;
  return p;
}

function despair(t) {
  const p = stand(t), w = ease(t / 0.9);
  p.lh = mix(p.lh, [-0.2, 0.52, 0.2], w); p.rh = mix(p.rh, [-0.2, 0.52, 0.2], w);
  p.le = p.re = mix([0.35, 0, -1], [1, 0.1, 0.35], w);
  p.sp = [0.2 * w + p.sp[0], p.sp[1], 0]; p.hd = [0.38 * w, 0.16 * sway(t, 1.1) * w, 0];
  p.p = [p.p[0], -0.03 * w - 0.012, 0]; p.fist = 0.2;
  return p;
}

function wave(t) {
  const p = stand(t), w = ease(t / 0.5);
  p.rh = mix(p.rh, [0.42 + 0.2 * Math.sin(t * 7.5), 0.62, 0.3], w); p.re = mix([0.35, 0, -1], [0.8, -1, 0], w);
  p.hd = [p.hd[0], p.hd[1], p.hd[2] - 0.08 * w]; p.fist = 0.05;
  return p;
}

function clap(t) {
  const p = stand(t), c = Math.pow(Math.abs(Math.sin(t * 7)), 0.7), w = ease(t / 0.4);
  p.lh = mix(p.lh, [-0.33 + 0.24 * c, -0.12, 0.66], w); p.rh = mix(p.rh, [-0.33 + 0.24 * c, -0.12, 0.66], w);
  p.le = p.re = mix([0.35, 0, -1], [0.35, -1, -0.3], w); p.fist = 0.05;
  return p;
}

function point(t) {
  const p = stand(t), w = ease((t - 0.1) / 0.45);
  p.rh = mix(p.rh, [0.0, 0.03 + 0.03 * sway(t, 3), 0.97], w); p.re = mix([0.35, 0, -1], [0.5, -1, 0], w);
  p.lh = mix(p.lh, [0.32, -0.62, 0.02], w); p.le = mix([0.35, 0, -1], [1, 0, -0.7], w);
  p.hd = [p.hd[0] + 0.05 * w, p.hd[1] * 0.5, 0]; p.sp = [p.sp[0] + 0.04 * w, p.sp[1] + 0.16 * w, 0];
  p.pointRight = w;
  return p;
}

// ── Recorded moves, from Quaternius' Universal Animation Library (moves.json) ──

let library = null;
export async function loadMoves(url) {
  const file = await (await fetch(url)).json();
  for (const clip of Object.values(file.clips)) {
    const raw = Uint8Array.from(atob(clip.turns), (c) => c.charCodeAt(0));
    clip.turns = Float32Array.from(new Int16Array(raw.buffer), (v) => v / 32767);
  }
  library = file;
}

const lengthOf = (name) => (library.clips[name].frames - 1) / library.fps;
const loop = (t, name) => t % lengthOf(name);
const once = (t) => t;                         // and stay as it ends
const thenRock = (from, to) => (t) => {        // play up to `to`, then back and forth to `from`
  if (t < to) return t;
  const u = ((t - to) / (to - from)) % 2;
  return to - (to - from) * (1 - Math.abs(1 - u));
};

// `hip` is the body's hip height: a taller one covers more ground with the same step.
function recorded(name, when = loop) {
  return (t, dur, { hip }) => ({
    library, clip: name, time: when(t, name), root: [0, 0, library.clips[name].speed * hip * t],
  });
}

// How high and how far back someone sits, in metres, for the stool under them.
export const seat = (hip) => { const h = library.clips.sit.hips; return [hip * (1 + h[1]) - 0.1, hip * h[2]]; };

const jog = recorded('jog');
function dribble(t, dur, o) {
  const p = jog(t, dur, o);
  // One touch per stride, as the right foot comes down: the ball jumps ahead, then slows
  // until that foot catches up with it.
  const stride = t / lengthOf('jog'), beat = (stride + 0.5) % 1;
  const ahead = 0.88 + 0.36 * Math.sin(Math.PI * Math.pow(beat, 0.7));
  p.ball = [-0.06 + 0.05 * Math.sin(stride * Math.PI), 0.11, p.root[2] + ahead];
  return p;
}

export const MOVES = {
  stand, talk, think, dribble, kick, save, celebrate, skypoint, despair, wave, clap, point,
  walk: recorded('walk'), run: recorded('sprint'), dance: recorded('dance'), sit: recorded('sit'),
  sit_talk: recorded('sit_talk'), kneel: recorded('kneel', thenRock(1.6, 3.2)), fall: recorded('fall', once),
  push: recorded('push'), punch: recorded('punch'), sneak: recorded('sneak'),
};
