// The page studio/characters.py films: it builds one scene from a spec, then draws it at any time
// asked for. Nothing here runs on a clock, so the same spec always gives the same frames.
import * as THREE from 'three';
import { Actor } from './actor.js';
import { MOVES, loadMoves, seat, STRIKE, clamp, ease } from './moves.js';

const V = (x = 0, y = 0, z = 0) => new THREE.Vector3(x, y, z);
const GOAL = { z: -16.5, width: 7.32, height: 2.44 };
const RAD = Math.PI / 180;

function seeded(seed) {                 // Math.random would change the crowd on every render
  return () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
}

function canvasTexture(w, h, draw) {
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  draw(c.getContext('2d'), w, h);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8;
  return t;
}

// ── The ball ─────────────────────────────────────────────────────────────

function makeBall() {
  const spots = [], g = (1 + Math.sqrt(5)) / 2;
  for (const a of [-1, 1]) for (const b of [-g, g]) spots.push(V(0, a, b), V(a, b, 0), V(b, 0, a));
  spots.forEach((s) => s.normalize());
  const map = canvasTexture(512, 256, (c, w, h) => {
    const img = c.createImageData(w, h), p = V();
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const th = (y / h) * Math.PI, ph = (x / w) * Math.PI * 2;
      p.set(-Math.cos(ph) * Math.sin(th), Math.cos(th), Math.sin(ph) * Math.sin(th));
      const near = spots.map((s) => s.dot(p)).sort((m, n) => n - m);
      const seam = Math.abs(near[0] - near[1]) < 0.012 ? 190 : 244;
      const v = near[0] > 0.935 ? 26 : seam;
      img.data.set([v, v, v + 2, 255], (y * w + x) * 4);
    }
    c.putImageData(img, 0, 0);
  });
  const ball = new THREE.Mesh(new THREE.SphereGeometry(0.11, 32, 20), new THREE.MeshStandardMaterial({ map, roughness: 0.45 }));
  ball.castShadow = true;
  return ball;
}

// ── Places ───────────────────────────────────────────────────────────────

function pitch(scene, day) {
  const random = seeded(7);
  scene.background = new THREE.Color(day ? '#9cc7e8' : '#070b18');
  scene.fog = new THREE.Fog(scene.background, day ? 45 : 26, day ? 150 : 95);
  const grass = canvasTexture(1024, 1024, (c, w, h) => {
    c.fillStyle = '#2f7a34'; c.fillRect(0, 0, w, h);
    for (let i = 0; i < 90000; i++) {
      const v = random();
      c.fillStyle = `rgba(${20 + 70 * v},${80 + 90 * v},${25 + 40 * v},.35)`;
      c.fillRect(random() * w, random() * h, 1.5, 2 + random() * 4);
    }
  });
  grass.wrapS = grass.wrapT = THREE.RepeatWrapping; grass.repeat.set(1, 1);
  const green = new THREE.Group();
  for (let i = -8; i < 8; i++) {        // mown in stripes, 5.5 m each
    const map = grass.clone(); map.repeat.set(24, 1.6); map.needsUpdate = true;
    const strip = new THREE.Mesh(new THREE.PlaneGeometry(90, 5.5), new THREE.MeshStandardMaterial({ map, roughness: 0.95, color: i % 2 ? '#ffffff' : '#c4d8bd' }));
    strip.rotation.x = -Math.PI / 2; strip.position.z = GOAL.z + 5.5 * (i + 0.5); strip.receiveShadow = true;
    green.add(strip);
  }
  scene.add(green);
  const chalk = new THREE.MeshStandardMaterial({ color: '#eef3ee', roughness: 0.9 });
  const line = (x, z, w, d) => {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, d), chalk);
    m.rotation.x = -Math.PI / 2; m.position.set(x, 0.006, z); m.receiveShadow = true; scene.add(m);
  };
  line(0, GOAL.z, 68, 0.12);
  for (const [half, deep] of [[20.16, 16.5], [9.16, 5.5]]) {
    line(0, GOAL.z + deep, half * 2, 0.12); line(-half, GOAL.z + deep / 2, 0.12, deep); line(half, GOAL.z + deep / 2, 0.12, deep);
  }
  const frame = new THREE.MeshStandardMaterial({ color: '#fbfbfb', roughness: 0.35 });
  const bar = (len, x, y, z, r) => {
    const m = new THREE.Mesh(new THREE.CylinderGeometry(0.06, 0.06, len, 16), frame);
    m.position.set(x, y, z); m.rotation.z = r; m.castShadow = true; scene.add(m);
  };
  bar(GOAL.height, -GOAL.width / 2, GOAL.height / 2, GOAL.z, 0); bar(GOAL.height, GOAL.width / 2, GOAL.height / 2, GOAL.z, 0);
  bar(GOAL.width + 0.12, 0, GOAL.height, GOAL.z, Math.PI / 2);
  const net = canvasTexture(128, 128, (c) => {
    c.clearRect(0, 0, 128, 128); c.strokeStyle = 'rgba(255,255,255,.85)'; c.lineWidth = 5; c.strokeRect(0, 0, 128, 128);
  });
  net.wrapS = net.wrapT = THREE.RepeatWrapping;
  const mesh = (w, h, x, y, z, rx, ry) => {
    const map = net.clone(); map.repeat.set(w / 0.16, h / 0.16); map.needsUpdate = true;
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ map, transparent: true, opacity: 0.45, side: THREE.DoubleSide, depthWrite: false }));
    m.position.set(x, y, z); m.rotation.set(rx, ry, 0); scene.add(m);
  };
  mesh(GOAL.width, GOAL.height, 0, GOAL.height / 2, GOAL.z - 2, 0, 0);
  mesh(GOAL.width, 2, 0, GOAL.height, GOAL.z - 1, Math.PI / 2, 0);
  for (const s of [-1, 1]) mesh(2, GOAL.height, (s * GOAL.width) / 2, GOAL.height / 2, GOAL.z - 1, 0, Math.PI / 2);

  // Stands on four sides: rows of people, painted once and out of focus.
  const people = canvasTexture(2048, 896, (c, w, h) => {
    c.fillStyle = day ? '#4a5468' : '#10131f'; c.fillRect(0, 0, w, h);
    const shirts = ['#6cb4e4', '#f4f7fb', '#dfe5ee', '#c8202f', '#2b3a67', '#8893a8', '#e8c95a', '#3b4254'];
    const faces = ['#e3b796', '#b98560', '#7d5238', '#f0cdb0'];
    for (let y = 14; y < h + 20; y += 27) for (let x = 0; x < w; x += 17) {
      if (random() < 0.07) continue;
      const px = x + random() * 7, py = y + random() * 6, arms = random() < 0.3;
      c.globalAlpha = (day ? 0.95 : 0.55) + random() * 0.05;
      c.fillStyle = shirts[Math.floor(random() * shirts.length)];
      c.fillRect(px - 6, py, 13, 20);
      if (arms) { c.fillRect(px - 8, py - 13, 3, 16); c.fillRect(px + 6, py - 13, 3, 16); }
      c.fillStyle = faces[Math.floor(random() * faces.length)];
      c.beginPath(); c.arc(px + 0.5, py - 5, 5, 0, 7); c.fill();
    }
    c.globalAlpha = 1; c.filter = 'blur(2.2px)'; c.drawImage(c.canvas, 0, 0); c.filter = 'none';
  });
  people.wrapS = THREE.RepeatWrapping;
  const crowd = new THREE.Group();
  const stand = (x, z, ry, w) => {
    const map = people.clone(); map.repeat.set(w / 40, 1); map.needsUpdate = true;
    const g = new THREE.Group(); g.position.set(x, 0, z); g.rotation.y = ry;
    const seats = new THREE.Mesh(new THREE.PlaneGeometry(w, 17), new THREE.MeshBasicMaterial({ map, color: day ? '#ffffff' : '#c9d2ea' }));
    seats.rotation.x = -0.62; seats.position.set(0, 8, -5);
    const board = new THREE.Mesh(new THREE.BoxGeometry(w, 1, 0.2), new THREE.MeshStandardMaterial({ color: day ? '#24507f' : '#1c3d78', emissive: '#12305f', emissiveIntensity: day ? 0.2 : 0.9 }));
    board.position.set(0, 0.5, 1.2);
    const roof = new THREE.Mesh(new THREE.BoxGeometry(w, 0.8, 9), new THREE.MeshStandardMaterial({ color: '#1a2030' }));
    roof.position.set(0, 18.5, -8);
    g.add(seats, board, roof); crowd.add(g);
  };
  stand(0, GOAL.z - 8, 0, 90); stand(-42, 10, Math.PI / 2, 80); stand(42, 10, -Math.PI / 2, 80); stand(0, 60, Math.PI, 90);
  scene.add(crowd);

  const glow = canvasTexture(128, 128, (c) => {
    const g = c.createRadialGradient(64, 64, 2, 64, 64, 64);
    g.addColorStop(0, 'rgba(255,255,255,1)'); g.addColorStop(0.16, 'rgba(235,243,255,.75)'); g.addColorStop(0.45, 'rgba(170,200,255,.16)'); g.addColorStop(1, 'rgba(120,160,255,0)');
    c.fillStyle = g; c.fillRect(0, 0, 128, 128);
  });
  const lamp = (x, y, z, size) => {
    const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: glow, blending: THREE.AdditiveBlending, depthWrite: false, fog: false, transparent: true }));
    s.position.set(x, y, z); s.scale.setScalar(size); scene.add(s); return s;
  };
  if (!day) for (const x of [-24, -14, -4.5, 4.5, 14, 24]) lamp(x, 17.2, GOAL.z - 10, 7);
  const flashes = Array.from({ length: day ? 0 : 26 }, () => {
    const s = lamp((random() - 0.5) * 70, 4 + random() * 11, 0, 1.1); s.position.z = GOAL.z - 9 - (s.position.y - 2) * 0.6;
    return { s, at: random() * 3, every: 1.7 + random() * 2.6 };
  });
  return { sun: day ? 3.4 : 2.7, sky: day ? ['#dcecff', '#5f7d52', 1.5] : ['#a9c0ee', '#4a6a50', 1.7], rim: day ? 0.8 : 2.4,
    tick: (t) => flashes.forEach((f) => { const u = (t + f.at) % f.every; f.s.material.opacity = u < 0.09 ? 1 : 0; }) };
}

function studio(scene, colour) {
  const base = new THREE.Color(colour), dark = base.clone().multiplyScalar(0.22), light = base.clone().lerp(new THREE.Color('#fff'), 0.12);
  scene.background = canvasTexture(64, 512, (c, w, h) => {
    const g = c.createLinearGradient(0, 0, 0, h);
    g.addColorStop(0, `#${dark.getHexString()}`); g.addColorStop(0.55, `#${light.getHexString()}`); g.addColorStop(1, `#${dark.getHexString()}`);
    c.fillStyle = g; c.fillRect(0, 0, w, h);
  });
  const floor = new THREE.Mesh(new THREE.CircleGeometry(3.2, 64), new THREE.MeshStandardMaterial({ color: base.clone().multiplyScalar(0.7), roughness: 0.8 }));
  floor.rotation.x = -Math.PI / 2; floor.receiveShadow = true;
  const edge = new THREE.Mesh(new THREE.CylinderGeometry(3.2, 3.3, 0.16, 64, 1, true), new THREE.MeshStandardMaterial({ color: light, roughness: 0.6 }));
  edge.position.y = -0.08;
  scene.add(floor, edge);
  return { sun: 2.8, sky: ['#ffffff', `#${light.getHexString()}`, 1.6], rim: 1.8, floor: [floor, edge] };
}

async function picture(scene, url, aspect) {   // the scene's own picture, with the characters in front
  const map = await new THREE.TextureLoader().loadAsync(url);
  map.colorSpace = THREE.SRGBColorSpace;
  const own = map.image.width / map.image.height, k = 1.06;
  map.repeat.set(Math.min(aspect / own, 1) / k, Math.min(own / aspect, 1) / k);
  scene.background = map;
  const shade = new THREE.Mesh(new THREE.PlaneGeometry(60, 60), new THREE.ShadowMaterial({ opacity: 0.42 }));
  shade.rotation.x = -Math.PI / 2; shade.receiveShadow = true; scene.add(shade);
  const spare = [1 - map.repeat.x, 1 - map.repeat.y];
  return { sun: 2.6, sky: ['#ffffff', '#8b8b90', 1.7], rim: 1.6,
    tick: (t, u) => map.offset.set(spare[0] / 2 + (u - 0.5) * 0.04, spare[1] / 2) };
}

// ── The camera ───────────────────────────────────────────────────────────

// height: metres of the scene seen top to bottom; at: what is in the middle of it.
// Captions sit in the lower third, so people stand a little above the middle.
const SHOTS = {
  full: { height: 2.75, at: 0.78, up: 1.15, from: 12, drift: 10 },
  medium: { height: 1.55, at: 1.27, up: 1.42, from: -10, drift: 12 },
  close: { height: 0.82, at: 1.52, up: 1.55, from: 14, drift: -10 },
  low: { height: 2.3, at: 1.2, up: 0.3, from: -14, drift: 14 },
  side: { height: 2.75, at: 0.8, up: 1.0, from: 78, drift: -8 },
  orbit: { height: 2.75, at: 0.8, up: 1.4, from: -70, drift: 140 },
  wide: { height: 6.2, at: 1.6, up: 1.9, from: 8, drift: 8 },
  behind: { height: 4.2, at: 1.45, up: 1.8, from: -4, drift: 5 },
  goal: { height: 4.7, at: 1.1, up: 1.2, from: -6, drift: 8 },
};

class Stage {
  async load(spec, width, height) {
    Object.assign(this, { spec, width, height });
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(1); this.renderer.setSize(width, height);
    this.renderer.shadowMap.enabled = true; this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.12;
    document.body.append(this.renderer.domElement);
    const scene = (this.scene = new THREE.Scene());
    this.camera = new THREE.PerspectiveCamera(30, width / height, 0.1, 400);
    const place = spec.set === 'picture' ? await picture(scene, spec.picture, width / height)
      : spec.set === 'studio' ? studio(scene, spec.colour) : pitch(scene, spec.set === 'pitch_day');
    this.place = place;
    scene.add(new THREE.HemisphereLight(...place.sky));
    this.sun = new THREE.DirectionalLight('#fff6e8', place.sun);
    this.sun.castShadow = true; this.sun.shadow.mapSize.set(2048, 2048); this.sun.shadow.bias = -0.0006; this.sun.shadow.normalBias = 0.02;
    Object.assign(this.sun.shadow.camera, { left: -4, right: 4, top: 4, bottom: -4, near: 1, far: 24 });
    this.rim = new THREE.DirectionalLight('#bcd2ff', place.rim);
    scene.add(this.sun, this.sun.target, this.rim, this.rim.target);

    await loadMoves('./models/moves.json');
    this.actors = await Promise.all(spec.cast.map((c) => Actor.create(c, spec.wardrobe)));
    const n = spec.cast.length;
    this.at = spec.cast.map((c, i) => {
      const keeper = c.move === 'save' && spec.set.startsWith('pitch');
      const row = n === 1 ? 0 : (i - (n - 1) / 2) * 1.15;
      return V(c.x ?? row, 0, c.z ?? (keeper ? GOAL.z + 0.6 : n > 2 && i % 2 ? -0.5 : 0));
    });
    this.actors.forEach((a) => scene.add(a.group));
    this.stools();
    // A runner covers a lot of grass: start as far to one side as they end up on the other.
    const lead = spec.cast[0];
    if (spec.set.startsWith('pitch') && lead.move !== 'kick' && lead.move !== 'save' && spec.cast.every((c) => c.x === null)) {
      const far = MOVES[lead.move](spec.length, spec.length, { hip: this.actors[0].hip }).root[2] * Math.sin(lead.face * RAD);
      this.at.forEach((p) => { p.x -= far / 2; });
    }
    this.ball = makeBall(); this.ball.visible = false; scene.add(this.ball);
    this.lastBall = null;
    return true;
  }

  stools() {                            // for everyone sitting down
    const wood = new THREE.MeshStandardMaterial({ color: '#4a3a30', roughness: 0.7 });
    this.spec.cast.forEach((c, i) => {
      if (!c.move.startsWith('sit')) return;
      const [high, back] = seat(this.actors[i].hip), stool = new THREE.Group();
      const top = new THREE.Mesh(new THREE.CylinderGeometry(0.21, 0.21, 0.05, 40), wood); top.position.y = high - 0.025;
      const leg = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.035, high, 20), wood); leg.position.y = high / 2;
      const foot = new THREE.Mesh(new THREE.CylinderGeometry(0.17, 0.19, 0.03, 40), wood); foot.position.y = 0.015;
      for (const m of [top, leg, foot]) { m.castShadow = m.receiveShadow = true; stool.add(m); }
      stool.position.copy(this.world(i, [0, 0, back]));
      this.scene.add(stool);
    });
  }

  // Where an actor stands and which way it faces, then where its own coordinates land.
  world(i, local) {
    return V(...local).applyAxisAngle(V(0, 1, 0), this.spec.cast[i].face * RAD).add(this.at[i]);
  }

  draw(t) {
    const { spec } = this, u = clamp(t / spec.length);
    let ball = null;
    const roots = this.actors.map((actor, i) => {
      const c = spec.cast[i], phase = i * 0.37;           // so a group doesn't move as one
      const timed = c.move === 'kick' || c.move === 'save';
      const goal = [0, 0, 0];
      const p = MOVES[c.move](timed ? t : t + phase, spec.length, { goal: c.move === 'kick' ? this.aim(i) : goal, hip: actor.hip });
      const start = MOVES[c.move](timed ? 0 : phase, spec.length, { hip: actor.hip }).root;
      const root = [p.root[0] - start[0], 0, p.root[2] - start[2]];
      const at = this.world(i, root);
      actor.group.position.copy(at); actor.group.rotation.y = c.face * RAD;
      actor.pose(p);
      if (p.ball && !ball) ball = this.world(i, [p.ball[0] - start[0], p.ball[1], p.ball[2] - start[2]]);
      return at;
    });
    this.ball.visible = Boolean(ball);
    if (ball) {
      this.ball.position.copy(ball);
      // Rolls by the distance covered: a pure function of time, so frames can be drawn in any order.
      const a = spec.cast[0].face * RAD, along = ball.x * Math.sin(a) + ball.z * Math.cos(a);
      this.ball.quaternion.setFromAxisAngle(V(Math.cos(a), 0, -Math.sin(a)), along / 0.11);
    }
    this.place.tick?.(t, u);
    this.frame(t, u, roots, ball);
    this.renderer.render(this.scene, this.camera);
  }

  aim(i) {                                                 // the goal's top corner, as the kicker sees it
    if (!this.spec.set.startsWith('pitch')) return undefined;
    const c = V(GOAL.width / 2 - 0.55, 1.95, GOAL.z - 1.2).sub(this.at[i]).applyAxisAngle(V(0, 1, 0), -this.spec.cast[i].face * RAD);
    return c.toArray();
  }

  frame(t, u, roots, ball) {
    const { spec, camera } = this, shot = SHOTS[spec.shot], aspect = this.width / this.height;
    const middle = V(); roots.forEach((r) => middle.add(r)); middle.divideScalar(roots.length);
    this.place.floor?.forEach((m) => { m.position.x = middle.x; m.position.z = middle.z; });  // nobody runs off it
    const wide = Math.max(...roots.map((r) => Math.abs(r.x - middle.x))) * 2;
    const tele = spec.shot === 'wide' || spec.shot === 'behind' || spec.shot === 'goal' ? 38 : 30;
    const lying = spec.cast[0].move === 'fall';
    // Room for everyone across the frame; a ball at someone's feet needs some too.
    const across = roots.length > 1 ? wide + (spec.shot === 'close' ? 0.6 : 1.15) : shot.height > 2 && ball ? 2.1 : lying ? 2.2 : 0;
    const high = shot.height > 2 && shot.height < 3 && spec.cast.some((c) => c.move === 'celebrate' || c.move === 'skypoint');
    const seen = Math.max(shot.height * (high ? 1.24 : 1), across / aspect);
    const distance = seen / 2 / Math.tan((tele / 2) * RAD) * (1.03 - 0.06 * ease(u));
    let angle = (shot.from + shot.drift * (u - 0.5)) * RAD, target = middle.clone();
    target.y = shot.at * (seen > shot.height ? 1 + 0.08 * (seen / shot.height - 1) : 1);
    if (roots.length === 1) {            // towards the ball, or to where the head lands
      const by = spec.cast[0].move === 'dribble' ? 0.45 : lying ? -0.6 * ease(t / 1.2) : 0, face = spec.cast[0].face * RAD;
      target.x += Math.sin(face) * by; target.z += Math.cos(face) * by;
    }
    if (spec.shot === 'behind') {
      // Over the shoulder; stays behind once the ball is gone.
      const face = spec.cast[0].face * RAD, k = ease((t - STRIKE) / 1.1);
      angle += face + Math.PI;
      target = this.at[0].clone().lerp(roots[0], 0.8); target.y = shot.at + 0.15 * k;
    }
    if (spec.shot === 'goal') {
      target.x = this.at[0].x + (roots[0].x - this.at[0].x) * 1.3; target.z = this.at[0].z;
    }
    camera.fov = tele; camera.aspect = aspect;
    const eye = target.clone().add(V(Math.sin(angle), 0, Math.cos(angle)).multiplyScalar(distance));
    eye.y = shot.up * (seen > shot.height ? 1.1 : 1);
    if (spec.set.startsWith('pitch')) eye.z = Math.max(eye.z, GOAL.z + 1.2);
    camera.position.copy(eye); camera.lookAt(target); camera.updateProjectionMatrix();

    // The lights travel with the action, set from the camera so faces are always lit.
    const right = V(1, 0, 0).applyQuaternion(camera.quaternion).setY(0).normalize();
    const back = eye.clone().sub(target).setY(0).normalize();
    this.sun.target.position.copy(target);
    this.sun.position.copy(target).addScaledVector(right, -4.5).addScaledVector(back, 5).add(V(0, 7.5, 0));
    this.rim.target.position.copy(target);
    this.rim.position.copy(target).addScaledVector(right, 5).addScaledVector(back, -6).add(V(0, 5, 0));
  }

  shoot(t, quality = 0.94) {
    this.draw(t);
    return this.renderer.domElement.toDataURL('image/jpeg', quality).slice('data:image/jpeg;base64,'.length);
  }
}

window.stage = new Stage();
