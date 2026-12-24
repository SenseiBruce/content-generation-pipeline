// One character: the Quaternius body and hair, clothes cut from the body's own mesh, and
// the arms, legs and spine bent to a pose from moves.js.
import * as THREE from 'three';
import { REST } from './moves.js';

const V = (x = 0, y = 0, z = 0) => new THREE.Vector3(x, y, z);
const loader = new THREE.GLTFLoader(), textures = new THREE.TextureLoader();
const loaded = new Map();
const once = (key, make) => { if (!loaded.has(key)) loaded.set(key, make()); return loaded.get(key); };
const model = (name) => once(`${name}.glb`, () => loader.loadAsync(`./models/${name}.glb`));
export const texture = (name, colour = true) => once(`${name}.jpg`, async () => {
  const t = await textures.loadAsync(`./models/${name}.jpg`);
  t.flipY = false; t.anisotropy = 8; t.wrapS = t.wrapT = THREE.RepeatWrapping;
  if (colour) t.colorSpace = THREE.SRGBColorSpace;
  return t;
});

// Where the clothes end, in metres on the body standing with its arms out. The mesh is
// cut there, so every size below is a hem line.
const FIT = {
  man: { chest: 1.3, neck: [1.525, -0.035], collar: [0.092, 0.06, 0.1], hem: 0.93, short: 0.43, wrist: 0.69, waist: 0.94, knee: 0.6, ankle: 0.1, sock: 0.45, shoe: 0.105 },
  woman: { chest: 1.29, neck: [1.475, -0.035], collar: [0.082, 0.06, 0.09], hem: 0.915, short: 0.36, wrist: 0.62, waist: 0.925, knee: 0.62, ankle: 0.09, sock: 0.44, shoe: 0.095 },
};
const PATTERNS = { plain: 0, stripes: 1, hoops: 2, halves: 3, sash: 4, checks: 5 };

const CUT = `
  // How far outside the neck hole: a scoop at the front, high at the back.
  float collar(vec3 r) {
    vec3 n = (r - vec3(0., uNeck.x, uNeck.y)) / vec3(uCollar.x, r.z > uNeck.y ? uCollar.y : uCollar.y * .35, uCollar.z);
    if (r.y > uNeck.x) n.y = 0.;
    return (length(n) - 1.) * .08;
  }
  bool inTop(vec3 r, float m) {
    return r.y > uTop.x + m && r.y < uNeck.x + .06 && abs(r.x) < uTop.y - m && collar(r) > m;
  }
  bool inBottom(vec3 r, float m) { return r.y < uBottom.x - m && r.y > uBottom.y + m && abs(r.x) < .5; }
  bool atWaist(vec3 r) { return r.y > uBottom.x - .03 && r.y < uTop.x + .03 && abs(r.x) < .5; }
  bool inSock(vec3 r, float m) { return r.y < uFeet.x - m && r.y > uFeet.y - .03; }
  bool inShoe(vec3 r, float m) { return r.y < uFeet.y - m; }
  bool inGlove(vec3 r, float m) { return abs(r.x) > uTop.z + m; }
`;

function cutter(material, uniforms, body) {
  material.onBeforeCompile = (s) => {
    Object.assign(s.uniforms, uniforms);
    s.vertexShader = 'attribute vec3 rest;\nvarying vec3 vRest;\nvarying vec3 vRestN;\n' + s.vertexShader
      .replace('#include <begin_vertex>', '#include <begin_vertex>\nvRest = rest; vRestN = normal;');
    s.fragmentShader = `varying vec3 vRest; varying vec3 vRestN;
      uniform vec2 uNeck; uniform vec3 uCollar; uniform vec3 uTop; uniform vec2 uBottom; uniform vec2 uFeet;
      uniform vec3 cTop; uniform vec3 cTop2; uniform vec3 cTrim; uniform vec3 cPart; uniform float uPattern;
      uniform sampler2D uNumber; uniform float uHasNumber;\n${CUT}` + s.fragmentShader
      .replace('#include <clipping_planes_fragment>', '#include <clipping_planes_fragment>\n' + body.cut)
      .replace('#include <color_fragment>', '#include <color_fragment>\n' + (body.paint ?? ''));
  };
  material.customProgramCacheKey = () => body.cut + (body.paint ?? '');
  return material;
}

const TOP_PAINT = `
  vec3 cloth = cTop;
  bool sleeve = abs(vRest.x) > .19 && vRest.y > 1.27;
  float across = sleeve ? vRest.z + .06 : vRest.x;
  if (uPattern > .5 && uPattern < 1.5) cloth = mix(cTop, cTop2, smoothstep(-.06, .06, cos(across * 6.28318 / .135)));
  else if (uPattern < 2.5 && uPattern > 1.5) cloth = mix(cTop, cTop2, smoothstep(-.06, .06, sin(vRest.y * 6.28318 / .16)));
  else if (uPattern < 3.5 && uPattern > 2.5) cloth = vRest.x > 0. ? cTop : cTop2;
  else if (uPattern < 4.5 && uPattern > 3.5) cloth = abs(vRest.y - 1.25 - vRest.x * 1.1) < .07 ? cTop2 : cTop;
  else if (uPattern > 4.5) cloth = mod(floor(across / .075) + floor(vRest.y / .075), 2.) < .5 ? cTop : cTop2;
  if (collar(vRest) < .014 || abs(vRest.x) > uTop.y - .016) cloth = cTrim;
  if (uHasNumber > .5) {
    vec2 at = vRestN.z < 0. ? vec2(.5 - vRest.x / .30, (vRest.y - 1.06) / .30) : vec2(.5 + (vRest.x) / .13, (vRest.y - 1.13) / .13);
    if (at.x > 0. && at.x < 1. && at.y > 0. && at.y < 1.) {
      vec4 num = texture2D(uNumber, at);
      cloth = mix(cloth, num.rgb / max(num.a, .001), num.a);
    }
  }
  diffuseColor.rgb = cloth;`;

// Block digits drawn as strokes, so a shirt looks the same whatever fonts a computer has.
const DIGITS = {
  0: [[0, 0, 1, 0, 1, 2, 0, 2, 0, 0]], 1: [[0.1, 0.35, 0.55, 0, 0.55, 2]], 2: [[0, 0, 1, 0, 1, 1, 0, 1, 0, 2, 1, 2]],
  3: [[0, 0, 1, 0, 1, 2, 0, 2], [0.25, 1, 1, 1]], 4: [[0, 0, 0, 1.15, 1, 1.15], [0.85, 0.5, 0.85, 2]], 5: [[1, 0, 0, 0, 0, 0.95, 1, 0.95, 1, 2, 0, 2]],
  6: [[1, 0, 0, 0, 0, 2, 1, 2, 1, 1, 0, 1]], 7: [[0, 0, 1, 0, 0.45, 2]], 8: [[0, 0, 1, 0, 1, 2, 0, 2, 0, 0], [0, 1, 1, 1]], 9: [[1, 1, 0, 1, 0, 0, 1, 0, 1, 2, 0, 2]],
};
function numberTexture(number, ink, edge) {
  const c = document.createElement('canvas'); c.width = c.height = 256;
  const g = c.getContext('2d'), text = String(number), w = 62, gap = 48, left = 128 - (text.length * w + (text.length - 1) * gap) / 2;
  g.lineJoin = 'round'; g.lineCap = 'round';
  for (const [colour, width] of [[edge, 44], [ink, 30]]) {
    g.strokeStyle = colour; g.lineWidth = width;
    [...text].forEach((d, i) => DIGITS[d].forEach((line) => {
      g.beginPath();
      for (let k = 0; k < line.length; k += 2) g.lineTo(left + i * (w + gap) + line[k] * w, 52 + line[k + 1] * 76);
      g.stroke();
    }));
  }
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8;
  return t;
}

// The body's surface inside `keep`, smoothed so muscles don't show, and pushed outwards.
function garment(geometry, keep, rounds, thickness, { restore = 0.8, hang = null, skin = null } = {}) {
  const pos = geometry.attributes.position, index = geometry.index, n = pos.count;
  const weld = new Map(), id = new Int32Array(n), points = [];
  for (let i = 0; i < n; i++) {
    const key = [pos.getX(i), pos.getY(i), pos.getZ(i)].map((v) => Math.round(v * 5e3)).join();
    if (!weld.has(key)) { weld.set(key, points.length); points.push(V().fromBufferAttribute(pos, i)); }
    id[i] = weld.get(key);
  }
  const near = points.map(() => new Set()), faces = [];
  for (let f = 0; f < index.count; f += 3) {
    const tri = [index.getX(f), index.getX(f + 1), index.getX(f + 2)];
    if (!tri.some((i) => keep(points[id[i]]))) continue;
    faces.push(...tri);
    const [a, b, c] = tri.map((i) => id[i]);
    near[a].add(b).add(c); near[b].add(a).add(c); near[c].add(a).add(b);
  }
  const smooth = (list) => list.map((p, i) => {
    if (near[i].size < 3) return p;
    const mean = V(); near[i].forEach((j) => mean.add(list[j]));
    return p.clone().lerp(mean.divideScalar(near[i].size), 0.5);
  });
  let now = points.map((p) => p.clone());
  for (let r = 0; r < rounds; r++) now = smooth(now);
  // Smoothing shrinks a limb. Put back what it lost, evenly, so the muscles stay hidden.
  let lost = points.map((p, i) => p.clone().sub(now[i]));
  for (let r = 0; r < 14; r++) lost = smooth(lost);
  now = now.map((p, i) => p.addScaledVector(lost[i], restore));
  if (hang) hang(now, near);
  const normals = points.map(() => V()), e1 = V(), e2 = V();
  for (let f = 0; f < faces.length; f += 3) {
    const [a, b, c] = [id[faces[f]], id[faces[f + 1]], id[faces[f + 2]]];
    e1.subVectors(now[b], now[a]); e2.subVectors(now[c], now[a]); e1.cross(e2);
    normals[a].add(e1); normals[b].add(e1); normals[c].add(e1);
  }
  normals.forEach((v) => v.normalize());
  const out = new THREE.BufferGeometry();
  for (const k of ['uv', 'skinIndex', 'skinWeight']) out.setAttribute(k, geometry.attributes[k]);
  if (skin) out.setAttribute('skinIndex', skin);
  const flat = new Float32Array(n * 3), p = new Float32Array(n * 3), q = new Float32Array(n * 3), at = V();
  for (let i = 0; i < n; i++) {
    const v = now[id[i]], m = normals[id[i]];
    v.toArray(flat, i * 3);
    at.copy(v).addScaledVector(m, thickness(points[id[i]])).toArray(p, i * 3); m.toArray(q, i * 3);
  }
  out.setAttribute('rest', new THREE.BufferAttribute(flat, 3));
  out.setAttribute('position', new THREE.BufferAttribute(p, 3));
  out.setAttribute('normal', new THREE.BufferAttribute(q, 3));
  out.setIndex(faces);
  return out;
}

// A shirt follows the hips, not the legs: stepping forward doesn't pull its hem along.
function offTheLegs(geometry, skeleton) {
  const names = skeleton.bones.map((b) => b.name), hips = names.indexOf('pelvis');
  const skin = geometry.attributes.skinIndex.clone();
  for (let i = 0; i < skin.array.length; i++) if (names[skin.array[i]].startsWith('thigh')) skin.array[i] = hips;
  return skin;
}

// A shirt hangs straight down from the chest instead of following waist and hips.
function hangFrom(chest, hem) {
  return (points, near) => {
    const torso = points.map((p, i) => (near[i].size && Math.abs(p.x) < 0.24 && p.y < chest + 0.02 ? i : -1)).filter((i) => i >= 0);
    const widest = (y, band) => {
      let x = 0, front = 0, back = 0;
      for (const i of torso) if (Math.abs(points[i].y - y) < band) { x = Math.max(x, Math.abs(points[i].x)); front = Math.max(front, points[i].z); back = Math.min(back, points[i].z); }
      return [x, front, back];
    };
    const [cx, cf, cb] = widest(chest - 0.02, 0.03), a1 = widest(1.0, 0.05), a2 = widest(hem, 0.05);
    const hx = Math.max(a1[0], a2[0]) + 0.012, hf = Math.max(a1[1], a2[1]) + 0.008, hb = Math.min(a1[2], a2[2]) - 0.008;
    for (const i of torso) {
      const p = points[i], w = Math.min(1, Math.max(0, (chest - p.y) / 0.16)), down = Math.min(1, Math.max(0, (chest - p.y) / (chest - hem)));
      const half = cx * 0.9 + (hx - cx * 0.9) * down ** 1.5, f = cf * 0.92 + (hf - cf * 0.92) * Math.sqrt(down), b = cb * 0.9 + (hb - cb * 0.9) * down;
      const mid = (f + b) / 2, deep = (f - b) / 2, a = Math.atan2((p.z - mid) / deep, p.x / half);
      // A rounded box: closer to how cloth hangs than an ellipse.
      const c = Math.cos(a), s = Math.sin(a), k = Math.pow(Math.abs(c) ** 2.2 + Math.abs(s) ** 2.2, -1 / 2.2);
      p.x += (c * k * half - p.x) * w; p.z += (mid + s * k * deep - p.z) * w;
    }
  };
}

const FINGERS = ['index', 'middle', 'ring', 'pinky'];
const X = V(1, 0, 0), Y = V(0, 1, 0), Z = V(0, 0, 1);

export class Actor {
  static async create(spec, wardrobe) {
    const actor = new Actor();
    await actor.build(spec, wardrobe);
    return actor;
  }

  async build(spec, wardrobe) {
    const who = spec.body, kit = wardrobe.kits[spec.kit], fit = FIT[who];
    this.group = new THREE.Group();
    const [gltf, skin, normal, eye] = await Promise.all([model(who), texture(who), texture(`${who}_normal`, false), texture('eye')]);
    const body = THREE.cloneSkinned(gltf.scene);
    this.scene = body; this.group.add(body);
    body.updateMatrixWorld(true);
    this.bones = {};
    body.traverse((o) => { if (o.isBone) this.bones[o.name] = o; });
    const longTop = kit.sleeves === 'long', longLegs = kit.legs === 'long';
    const colour = (hex) => ({ value: new THREE.Color(hex) });
    const uniforms = {
      uNeck: { value: new THREE.Vector2(...fit.neck) }, uCollar: { value: V(...fit.collar) },
      uTop: { value: V(fit.hem, longTop ? fit.wrist : fit.short, kit.gloves ? fit.wrist - 0.02 : 9) },
      uBottom: { value: new THREE.Vector2(fit.waist, longLegs ? fit.ankle : fit.knee) },
      uFeet: { value: new THREE.Vector2(fit.sock, fit.shoe) },
      cTop: colour(kit.top), cTop2: colour(kit.top2 ?? kit.top), cTrim: colour(kit.trim), uPattern: { value: PATTERNS[kit.pattern] ?? 0 },
      uHasNumber: { value: spec.number ? 1 : 0 },
      uNumber: { value: spec.number ? numberTexture(spec.number, kit.number ?? kit.trim, kit.pattern === 'plain' ? kit.top : '#ffffff') : null },
    };
    const add = (geometry, material, source) => {
      const mesh = new THREE.SkinnedMesh(geometry, material);
      mesh.castShadow = mesh.receiveShadow = true; mesh.frustumCulled = false;
      source.parent.add(mesh); mesh.bind(source.skeleton, source.bindMatrix);
      return mesh;
    };
    const hairColour = new THREE.Color(wardrobe.hair_colours[spec.hair_colour]);
    const hairMaterial = async (n) => new THREE.MeshStandardMaterial({
      map: await texture(`hair_${n}`), normalMap: await texture(`hair_${n}_normal`, false),
      color: hairColour.clone().multiplyScalar(1.7), roughness: 0.62, side: THREE.DoubleSide });
    const meshes = []; body.traverse((o) => { if (o.isSkinnedMesh) meshes.push(o); });
    for (const mesh of meshes) {
      mesh.frustumCulled = false; mesh.castShadow = mesh.receiveShadow = true;
      const name = mesh.material.name;
      if (/Eye/.test(name)) mesh.material = new THREE.MeshStandardMaterial({ map: eye, roughness: 0.25 });
      else if (/Hair/.test(name)) mesh.material = await hairMaterial(who === 'man' ? 1 : 2);
      else {
        const g = mesh.geometry.clone(); g.setAttribute('rest', g.attributes.position);
        mesh.geometry = g;
        const bare = 'if (atWaist(vRest) || inTop(vRest, .02) || inBottom(vRest, .02) || (uBottom.y > .3 && inSock(vRest, .012)) || inShoe(vRest, .0) || inGlove(vRest, .02)) discard;';
        const paint = 'diffuseColor.rgb *= 1.5;';
        mesh.material = cutter(new THREE.MeshStandardMaterial({ map: skin, normalMap: normal, normalScale: new THREE.Vector2(0.6, 0.6),
          color: new THREE.Color(wardrobe.skins[spec.skin]), roughness: 0.62 }), { ...uniforms, cPart: colour('#fff') }, { cut: bare, paint });
        const cloth = (keep, rounds, thick, test, paintWith, hex, rough = 0.85, shape = {}) => add(garment(g, keep, rounds, thick, shape),
          cutter(new THREE.MeshStandardMaterial({ roughness: rough, side: THREE.DoubleSide }), { ...uniforms, cPart: colour(hex) }, { cut: `if (!${test}) discard;`, paint: paintWith }), mesh);
        const flat = 'diffuseColor.rgb = cPart;';
        const sleeve = longTop ? fit.wrist : fit.short;
        cloth((p) => p.y > fit.hem - 0.09 && p.y < fit.neck[0] + 0.07 && Math.abs(p.x) < sleeve + 0.06, 9,
          (p) => 0.012 + (longTop ? 0 : 0.016) * Math.max(0, Math.min(1, (Math.abs(p.x) - 0.2) / 0.2)),
          'inTop(vRest, 0.)', TOP_PAINT, '#fff', 0.85, { hang: hangFrom(fit.chest, fit.hem), skin: offTheLegs(g, mesh.skeleton) });
        cloth((p) => p.y < fit.waist + 0.08 && p.y > (longLegs ? fit.ankle : fit.knee) - 0.09 && Math.abs(p.x) < 0.5, 8,
          (p) => 0.01 + (longLegs ? 0.012 : 0.03 * Math.max(0, (0.9 - p.y) / 0.3)), 'inBottom(vRest, 0.)',
          longLegs ? flat : 'diffuseColor.rgb = vRest.y < uBottom.y + .012 ? cTrim : cPart;', kit.bottom);
        if (!longLegs) cloth((p) => p.y < fit.sock + 0.06 && p.y > 0.05, 3, () => 0.006, 'inSock(vRest, 0.)',
          'diffuseColor.rgb = vRest.y > uFeet.x - .03 ? cTrim : cPart;', kit.socks);
        cloth((p) => p.y < fit.shoe + 0.03, 45, () => 0.02, 'inShoe(vRest, 0.)', flat, kit.shoes, 0.45, { restore: 0.15 });
        if (kit.gloves) cloth((p) => Math.abs(p.x) > fit.wrist - 0.05, 2, () => 0.011, 'inGlove(vRest, 0.)', flat, kit.gloves, 0.7);
      }
    }
    const hairs = { parted: 'parted', long: 'long', buns: 'buns', buzzed: who === 'man' ? 'buzzed' : 'buzzed_woman' };
    const styles = [hairs[spec.hair], spec.beard && who === 'man' ? 'beard' : null].filter(Boolean);
    for (const style of styles) {
      const hair = await model(`hair_${style}`);
      let source; hair.scene.traverse((o) => { if (o.isSkinnedMesh) source = o; });
      const bones = source.skeleton.bones.map((b) => this.bones[b.name]);
      const mesh = new THREE.SkinnedMesh(source.geometry, await hairMaterial(/_2/.test(source.material.name) ? 2 : 1));
      mesh.castShadow = mesh.receiveShadow = true; mesh.frustumCulled = false;
      body.add(mesh); mesh.bind(new THREE.Skeleton(bones, source.skeleton.boneInverses), source.bindMatrix);
    }
    this.measure();
  }

  // The skeleton as it stands in the file: everything below is turned relative to this.
  measure() {
    this.rest = {}; this.now = {};
    for (const [name, bone] of Object.entries(this.bones)) {
      this.rest[name] = { q: bone.getWorldQuaternion(new THREE.Quaternion()), p: bone.getWorldPosition(V()), local: bone.quaternion.clone(), at: bone.position.clone(), parent: bone.parent?.isBone ? bone.parent.name : null };
    }
    this.hip = this.rest.pelvis.p.y;
    const d = (a, b) => this.rest[a].p.distanceTo(this.rest[b].p);
    this.arm = [d('upperarm_l', 'lowerarm_l'), d('lowerarm_l', 'hand_l')];
    this.leg = [d('thigh_l', 'calf_l'), d('calf_l', 'foot_l')];
  }

  turn(name, q) {                       // q: the bone's orientation in the actor's own space
    const r = this.rest[name], parent = r.parent ? (this.now[r.parent] ?? this.rest[r.parent]) : null;
    const bone = this.bones[name];
    const pq = parent ? parent.q : new THREE.Quaternion();
    bone.quaternion.copy(pq.clone().invert().multiply(q));
    const p = parent ? parent.p.clone().add(bone.position.clone().applyQuaternion(pq)) : r.p.clone();
    this.now[name] = { q: q.clone(), p };
    return this.now[name];
  }

  limb(names, lengths, target, pole, restDirs, restPole) {
    const start = this.follow(names[0]).p;
    const [a, b] = lengths, reach = target.clone().sub(start);
    const d = Math.min(Math.max(reach.length(), Math.abs(a - b) + 0.01), (a + b) * 0.999);
    const dir = reach.normalize();
    const side = pole.clone().addScaledVector(dir, -pole.dot(dir)).normalize();
    const cos = (a * a + d * d - b * b) / (2 * a * d), sin = Math.sqrt(Math.max(0, 1 - cos * cos));
    const upper = dir.clone().multiplyScalar(cos).addScaledVector(side, sin);
    const mid = start.clone().addScaledVector(upper, a), end = start.clone().addScaledVector(dir, d);
    const lower = end.clone().sub(mid).normalize();
    const aim = (v, i) => basis(v, side).multiply(basis(restDirs[i], restPole).invert()).multiply(this.rest[names[i]].q);
    this.turn(names[0], aim(upper, 0));
    this.turn(names[1], aim(lower, 1));
    return basis(lower, side).multiply(basis(restDirs[1], restPole).invert());
  }

  follow(name) {                        // carried along by its parent, not turned itself
    const r = this.rest[name], parent = this.now[r.parent] ?? this.rest[r.parent];
    const turned = parent.q.clone().multiply(this.rest[r.parent].q.clone().invert()).multiply(r.q);
    return this.turn(name, turned);
  }

  // A recorded move from moves.json. Each bone is turned as far from its own T-pose as the
  // recorded one was, so any body can play it.
  play(library, name, time) {
    const clip = library.clips[name], last = clip.frames - 1, at = Math.min(Math.max(time * library.fps, 0), last);
    const n = Math.min(Math.floor(at), last - 1), u = at - n, R = this.rest, size = library.bones.length * 4;
    const turned = (frame, i) => new THREE.Quaternion().fromArray(clip.turns, frame * size + i * 4).normalize();
    this.now = {};
    this.turn('root', R.root.q);
    library.bones.forEach((bone, i) => {
      const q = turned(n, i).slerp(turned(n + 1, i), u).multiply(R[bone].q);
      if (bone !== 'pelvis') { this.turn(bone, q); return; }
      const from = V().fromArray(clip.hips, n * 3), moved = from.lerp(V().fromArray(clip.hips, n * 3 + 3), u);
      const p = moved.multiplyScalar(this.hip).add(R.pelvis.p), back = R.root.q.clone().invert();
      this.bones.pelvis.quaternion.copy(back.clone().multiply(q));
      this.bones.pelvis.position.copy(p.clone().sub(R.root.p).applyQuaternion(back));
      this.now.pelvis = { q, p };
    });
  }

  pose(given) {
    if (given.clip) { this.play(given.library, given.clip, given.time); return; }
    const o = { ...REST, ...given };
    const euler = ([x, y, z], k = 1) => new THREE.Quaternion().setFromEuler(new THREE.Euler(x * k, y * k, z * k, 'YXZ'));
    this.now = {};
    const R = this.rest;
    this.turn('root', R.root.q);
    this.bones.pelvis.position.copy(R.pelvis.at);
    const hips = V(...o.p).add(R.pelvis.p);
    let turn = euler(o.pr);
    const pq = turn.clone().multiply(R.pelvis.q);
    this.bones.pelvis.quaternion.copy(R.root.q.clone().invert().multiply(pq));
    this.bones.pelvis.position.copy(hips.clone().sub(R.root.p).applyQuaternion(R.root.q.clone().invert()));
    this.now.pelvis = { q: pq, p: hips };
    const hipTurn = turn.clone();
    for (const s of ['spine_01', 'spine_02', 'spine_03']) { turn = turn.clone().multiply(euler(o.sp, 1 / 3)); this.turn(s, turn.clone().multiply(R[s].q)); }
    const chest = turn.clone();
    turn = turn.clone().multiply(euler(o.hd, 0.4)); this.turn('neck_01', turn.clone().multiply(R.neck_01.q));
    turn = turn.clone().multiply(euler(o.hd, 0.6)); this.turn('Head', turn.clone().multiply(R.Head.q));

    for (const [side, sign] of [['l', 1], ['r', -1]]) {
      const n = (b) => `${b}_${side}`;
      const hand = o[side + 'h'], elbow = o[side + 'e'];
      // Shoulders rise with the hands.
      const raise = Math.max(0, hand[1]) * 0.38 - Math.max(0, -hand[1]) * 0.1;
      const forward = Math.max(0, hand[2]) * 0.16 + Math.max(0, -hand[0]) * 0.2;
      const lift = chest.clone().multiply(new THREE.Quaternion().setFromEuler(new THREE.Euler(0, -sign * forward, sign * raise)));
      this.turn(n('clavicle'), lift.multiply(R[n('clavicle')].q));
      const shoulder = this.follow(n('upperarm')).p, reach = this.arm[0] + this.arm[1];
      const target = V(hand[0] * sign, hand[1], hand[2]).multiplyScalar(reach).applyQuaternion(chest).add(shoulder);
      const pole = V(elbow[0] * sign, elbow[1], elbow[2]).applyQuaternion(chest);
      const out = V(sign, 0, 0);
      this.limb([n('upperarm'), n('lowerarm')], this.arm, target, pole, [out, out], V(0, 0, -1));
      this.follow(n('hand'));
      const pointing = side === 'r' ? Math.max(o.point ?? 0, o.pointRight ?? 0) : (o.point ?? 0);
      for (const f of FINGERS) {
        const curl = pointing > 0.5 ? (f === 'index' ? 0.02 : 1) : o.fist;
        ['01', '02', '03'].forEach((j, i) => this.curl(`${f}_${j}_${side}`, Z, -sign * curl * [1.25, 1.55, 1.0][i]));
      }
      const thumb = pointing > 0.5 ? 0.8 : o.fist;
      ['01', '02', '03'].forEach((j, i) => this.curl(`thumb_${j}_${side}`, Y, sign * thumb * [0.35, 0.5, 0.6][i]));

      const foot = o[side + 'f'], ankle = R[n('foot')].p, knee = o[side + 'k'];
      const ground = V(ankle.x + foot[0] * sign, ankle.y + foot[1], ankle.z + foot[2]);
      const pitch = o[side + 'fp'];
      if (pitch > 0) ground.y += Math.sin(Math.min(pitch, 1.3)) * 0.13 * (1 - o.air);  // heel lifts, toes stay
      const flying = ground.clone().sub(R.pelvis.p).applyQuaternion(hipTurn).add(hips);
      const at = ground.lerp(flying, o.air);
      const bend = V(knee[0] * sign, knee[1], knee[2]);
      bend.lerp(bend.clone().applyQuaternion(hipTurn), Math.max(o.air, 0.5));
      const shin = this.limb([n('thigh'), n('calf')], this.leg, at, bend, [V(0, -1, 0), V(0, -1, 0)], Z);
      const flat = new THREE.Quaternion().setFromEuler(new THREE.Euler(pitch, sign * 0.12, 0));
      const loose = shin.multiply(new THREE.Quaternion().setFromAxisAngle(X, pitch * 0.8));
      this.turn(n('foot'), flat.slerp(loose, o.air).multiply(R[n('foot')].q));
      this.follow(n('ball'));
      if (pitch > 0 && o.air < 0.5 && foot[1] < 0.02) this.curl(n('ball'), X, -pitch * 0.85);
    }
  }

  curl(name, axis, angle) {
    const r = this.rest[name], pq = this.rest[r.parent].q;
    const turned = pq.clone().invert().multiply(new THREE.Quaternion().setFromAxisAngle(axis, angle)).multiply(pq);
    this.bones[name].quaternion.copy(turned.multiply(r.local));
  }
}

function basis(dir, pole) {
  const x = dir.clone().normalize(), y = pole.clone().addScaledVector(x, -pole.dot(x)).normalize();
  return new THREE.Quaternion().setFromRotationMatrix(new THREE.Matrix4().makeBasis(x, y, x.clone().cross(y)));
}
