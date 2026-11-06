/*
 * DoseHearth home page: scroll-driven 3D story.
 *
 * Progressive enhancement. The page is a complete, static, styled hero
 * without this file. We only add the `dh-3d` class (which swaps the static
 * illustration for the canvas) after three.js has loaded from the CDN and a
 * WebGL renderer was created successfully.
 */

// Exact, pinned version. ES module build from the CDN.
const THREE_URL = "https://cdn.jsdelivr.net/npm/three@0.170.0/build/three.module.js";
const IMPORT_TIMEOUT_MS = 10000;

const root = document.documentElement;
const stage = document.getElementById("dh-stage");
const canvas = document.getElementById("dh-canvas");
const flow = document.getElementById("dh-flow");

function fail(reason) {
  root.classList.remove("dh-3d");
  root.classList.add("dh-3d-failed");
  if (reason) console.info("[DoseHearth] 3D hero disabled:", reason);
}

async function main() {
  if (!stage || !canvas || !flow) return;
  const stations = Array.from(flow.querySelectorAll(".dh-station"));
  if (stations.length < 2) return;

  let THREE;
  try {
    THREE = await Promise.race([
      import(THREE_URL),
      new Promise((_, rej) => setTimeout(() => rej(new Error("three.js import timed out")), IMPORT_TIMEOUT_MS)),
    ]);
  } catch (err) {
    return fail(err && err.message);
  }

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({
      canvas,
      alpha: true,
      antialias: true,
      powerPreference: "high-performance",
    });
  } catch (err) {
    return fail("WebGL unavailable");
  }

  try {
    start(THREE, renderer, stations);
  } catch (err) {
    console.error(err);
    try {
      renderer.dispose();
    } catch (_) {
      /* ignore */
    }
    fail("scene setup failed");
  }
}

function start(THREE, renderer, stations) {
  const {
    Color, Vector3, Group, Mesh, Shape, Path, ExtrudeGeometry, ShapeGeometry, CapsuleGeometry, CylinderGeometry,
    BoxGeometry, RingGeometry, SphereGeometry, TubeGeometry, BufferGeometry, BufferAttribute,
    MeshStandardMaterial, MeshBasicMaterial, PointsMaterial, LineDashedMaterial, SpriteMaterial,
    InstancedMesh, Object3D, Points, Sprite, Line, Scene, PerspectiveCamera, HemisphereLight, DirectionalLight,
    PointLight, CatmullRomCurve3, CanvasTexture, SRGBColorSpace, NormalBlending, AdditiveBlending, DoubleSide,
    MathUtils,
  } = THREE;

  const reduceMq = window.matchMedia("(prefers-reduced-motion: reduce)");
  let reduced = reduceMq.matches;
  const body = document.body;
  const isDark = () => body.getAttribute("data-md-color-scheme") === "slate";

  // ---------------------------------------------------------------- palette
  const C = {
    plum: 0x66406f,
    plumLight: 0x9a73a5,
    plumDark: 0x3e2447,
    coral: 0xe77b62,
    amber: 0xe9a34a,
    sage: 0x789b81,
    cream: 0xfffaf2,
  };

  renderer.setClearColor(0x000000, 0);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));

  const scene = new Scene();
  const camera = new PerspectiveCamera(38, 1, 0.1, 200);

  // ------------------------------------------------------------------ lights
  const hemi = new HemisphereLight(0xfff1e6, 0x51305b, 1.15);
  const sun = new DirectionalLight(0xffffff, 2.1);
  sun.position.set(3, 6, 7);
  scene.add(hemi, sun);

  // ---------------------------------------------------------------- textures
  function radialTexture(stops) {
    const c = document.createElement("canvas");
    c.width = c.height = 128;
    const g = c.getContext("2d");
    const grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
    stops.forEach(([o, col]) => grad.addColorStop(o, col));
    g.fillStyle = grad;
    g.fillRect(0, 0, 128, 128);
    const t = new CanvasTexture(c);
    t.colorSpace = SRGBColorSpace;
    return t;
  }
  const glowTex = radialTexture([
    [0, "rgba(255,190,140,1)"],
    [0.35, "rgba(240,130,100,0.55)"],
    [1, "rgba(240,130,100,0)"],
  ]);

  function screenTexture(title, sub, state) {
    const c = document.createElement("canvas");
    c.width = 256;
    c.height = 448;
    const g = c.getContext("2d");
    const bg = g.createLinearGradient(0, 0, 0, 448);
    bg.addColorStop(0, "#fff4e6");
    bg.addColorStop(1, "#f6dcd5");
    g.fillStyle = bg;
    g.fillRect(0, 0, 256, 448);
    g.fillStyle = "#3e2447";
    g.font = "700 22px system-ui, sans-serif";
    g.fillText("9:41", 20, 40);
    // reminder card
    g.fillStyle = "#ffffff";
    roundRect(g, 18, 110, 220, 150, 22);
    g.fill();
    g.fillStyle = state === "offline" ? "#789b81" : "#e77b62";
    g.beginPath();
    g.arc(52, 150, 16, 0, Math.PI * 2);
    g.fill();
    g.fillStyle = "#3e2447";
    g.font = "700 22px system-ui, sans-serif";
    g.fillText(title, 78, 156);
    g.fillStyle = "#6c626d";
    g.font = "500 17px system-ui, sans-serif";
    g.fillText(sub, 40, 198);
    g.fillStyle = "#51305b";
    roundRect(g, 40, 214, 100, 32, 16);
    g.fill();
    g.fillStyle = "#fff";
    g.font = "700 15px system-ui, sans-serif";
    g.fillText("Taken", 68, 236);
    if (state === "offline") {
      g.fillStyle = "#789b81";
      g.font = "700 15px system-ui, sans-serif";
      g.fillText("Offline  -  saved on device", 28, 300);
    }
    const t = new CanvasTexture(c);
    t.colorSpace = SRGBColorSpace;
    t.anisotropy = 4;
    return t;
  }

  function roundRect(g, x, y, w, h, r) {
    g.beginPath();
    g.moveTo(x + r, y);
    g.arcTo(x + w, y, x + w, y + h, r);
    g.arcTo(x + w, y + h, x, y + h, r);
    g.arcTo(x, y + h, x, y, r);
    g.arcTo(x, y, x + w, y, r);
    g.closePath();
  }

  // --------------------------------------------------------------- materials
  const mats = {
    house: new MeshStandardMaterial({ color: C.plum, roughness: 0.5, metalness: 0.1 }),
    heart: new MeshStandardMaterial({
      color: C.coral,
      emissive: 0xe0553a,
      emissiveIntensity: 0.9,
      roughness: 0.4,
    }),
    cream: new MeshStandardMaterial({ color: C.cream, roughness: 0.55 }),
    amber: new MeshStandardMaterial({ color: C.amber, roughness: 0.4, emissive: 0x6b3f08, emissiveIntensity: 0.5 }),
    sage: new MeshStandardMaterial({ color: C.sage, roughness: 0.5 }),
    ledSage: new MeshBasicMaterial({ color: 0xa8e0b4 }),
    slab: new MeshStandardMaterial({ color: C.plumDark, roughness: 0.6, metalness: 0.2 }),
    phone: new MeshStandardMaterial({ color: C.plumDark, roughness: 0.4, metalness: 0.25 }),
    paper: new MeshStandardMaterial({ color: 0xfffaf2, roughness: 0.8, side: DoubleSide }),
    ink: new MeshStandardMaterial({ color: C.plum, roughness: 0.7 }),
    glass: new MeshStandardMaterial({
      color: C.amber,
      roughness: 0.15,
      transparent: true,
      opacity: 0.82,
      emissive: 0x6b3f08,
      emissiveIntensity: 0.35,
    }),
  };
  const glowSprites = [];
  const glowMats = [];

  function addGlow(parent, x, y, z, size, color) {
    const m = new SpriteMaterial({
      map: glowTex,
      color,
      transparent: true,
      depthWrite: false,
      opacity: 0.8,
      blending: AdditiveBlending,
    });
    const s = new Sprite(m);
    s.position.set(x, y, z);
    s.scale.set(size, size, 1);
    s.userData.base = size;
    parent.add(s);
    glowSprites.push(s);
    glowMats.push(m);
    return s;
  }

  // ---------------------------------------------------------------- geometry
  function roundedShape(w, h, r) {
    const s = new Shape();
    const x = -w / 2;
    const y = -h / 2;
    s.moveTo(x + r, y);
    s.lineTo(x + w - r, y);
    s.quadraticCurveTo(x + w, y, x + w, y + r);
    s.lineTo(x + w, y + h - r);
    s.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    s.lineTo(x + r, y + h);
    s.quadraticCurveTo(x, y + h, x, y + h - r);
    s.lineTo(x, y + r);
    s.quadraticCurveTo(x, y, x + r, y);
    return s;
  }

  function extrude(shape, depth, bevel = 0.04) {
    const g = new ExtrudeGeometry(shape, {
      depth,
      bevelEnabled: bevel > 0,
      bevelThickness: bevel,
      bevelSize: bevel,
      bevelSegments: 3,
      curveSegments: 18,
    });
    g.translate(0, 0, -depth / 2);
    return g;
  }

  function heartShape(scale) {
    const s = new Shape();
    const n = 64;
    for (let i = 0; i <= n; i++) {
      const t = (i / n) * Math.PI * 2;
      const x = 16 * Math.pow(Math.sin(t), 3);
      const y = 13 * Math.cos(t) - 5 * Math.cos(2 * t) - 2 * Math.cos(3 * t) - Math.cos(4 * t);
      if (i === 0) s.moveTo((x / 17) * scale, (y / 17) * scale);
      else s.lineTo((x / 17) * scale, (y / 17) * scale);
    }
    return s;
  }

  function houseGeometry() {
    const outer = new Shape();
    outer.moveTo(-1.55, -1.25);
    outer.lineTo(1.55, -1.25);
    outer.lineTo(1.55, 0.5);
    outer.lineTo(0, 1.95);
    outer.lineTo(-1.55, 0.5);
    outer.closePath();
    const hole = new Path();
    hole.moveTo(-1.12, -0.85);
    hole.lineTo(-1.12, 0.33);
    hole.lineTo(0, 1.38);
    hole.lineTo(1.12, 0.33);
    hole.lineTo(1.12, -0.85);
    hole.closePath();
    outer.holes.push(hole);
    return extrude(outer, 0.5, 0.07);
  }

  const houseGeo = houseGeometry();
  const heartGeo = extrude(heartShape(1.0), 0.25, 0.06);

  // Capsule with a two-tone (bright / darker) body via vertex colours.
  function capsuleGeometry() {
    const g = new CapsuleGeometry(0.13, 0.34, 6, 16);
    const pos = g.getAttribute("position");
    const col = new Float32Array(pos.count * 3);
    for (let i = 0; i < pos.count; i++) {
      const k = pos.getY(i) > 0 ? 1 : 0.55;
      col[i * 3] = col[i * 3 + 1] = col[i * 3 + 2] = k;
    }
    g.setAttribute("color", new BufferAttribute(col, 3));
    return g;
  }

  // -------------------------------------------------------------- stations
  const S = [
    new Vector3(0, 0, 0),
    new Vector3(5.2, -0.3, -13),
    new Vector3(-5.2, 0, -26),
    new Vector3(0, 0.2, -39),
  ];
  const stationGroups = S.map((p) => {
    const g = new Group();
    g.position.copy(p);
    scene.add(g);
    return g;
  });

  function makeHouse(welcome) {
    const g = new Group();
    const frame = new Mesh(houseGeo, mats.house);
    g.add(frame);
    const heart = new Mesh(heartGeo, mats.heart);
    heart.position.set(0, -0.05, 0);
    heart.scale.setScalar(0.78);
    g.add(heart);
    // capsule leaning on the heart, as in the logo
    const cap = new Mesh(new CapsuleGeometry(0.13, 0.4, 6, 16), mats.cream);
    const capTip = new Mesh(new CapsuleGeometry(0.13, 0.02, 6, 16), mats.amber);
    capTip.position.y = -0.22;
    cap.add(capTip);
    cap.position.set(0.12, -0.05, 0.3);
    cap.rotation.z = 0.6;
    g.add(cap);
    const glow = addGlow(g, 0, -0.05, -0.55, welcome ? 9 : 7, 0xff9a70);
    g.userData = { heart, glow, cap };
    return g;
  }

  // Station 0: household server -- house + small server stack.
  const house0 = makeHouse(false);
  stationGroups[0].add(house0);
  const server = new Group();
  [0, 1, 2].forEach((i) => {
    const slab = new Mesh(extrude(roundedShape(1.5, 0.3, 0.09), 0.9, 0.03), mats.slab);
    slab.position.set(0, i * 0.4, 0);
    server.add(slab);
    const led = new Mesh(new SphereGeometry(0.045, 10, 10), mats.ledSage);
    led.position.set(-0.55, i * 0.4, 0.5);
    server.add(led);
    const led2 = led.clone();
    led2.position.x = -0.4;
    server.add(led2);
    const bar = new Mesh(new BoxGeometry(0.5, 0.03, 0.02), mats.amber);
    bar.position.set(0.3, i * 0.4, 0.49);
    server.add(bar);
  });
  server.position.set(0, -2.35, 0.9);
  stationGroups[0].add(server);
  const pedestal = new Mesh(new CylinderGeometry(2.0, 2.2, 0.12, 48), mats.slab);
  pedestal.position.set(0, -2.7, 0.4);
  pedestal.material = new MeshStandardMaterial({ color: C.plumDark, roughness: 0.7, transparent: true, opacity: 0.55 });
  stationGroups[0].add(pedestal);

  // Station 1: phones + reminder pulses.
  const phones = [];
  const pulses = [];
  const hub = new Mesh(extrude(roundedShape(0.9, 0.9, 0.2), 0.5, 0.05), mats.slab);
  hub.position.set(0, -0.4, -1.2);
  stationGroups[1].add(hub);
  const hubLed = new Mesh(new SphereGeometry(0.07, 12, 12), mats.ledSage);
  hubLed.position.set(0, -0.4, -0.9);
  stationGroups[1].add(hubLed);
  addGlow(stationGroups[1], 0, -0.4, -1.8, 4, 0x9fd5a8);

  const phoneDefs = [
    { x: -1.7, y: 0.1, z: 0.2, ry: 0.35, title: "Morning dose", sub: "Time for 1 tablet", state: "ok" },
    { x: 0.1, y: 0.7, z: 0.9, ry: 0, title: "Reminder", sub: "Evening dose due", state: "ok" },
    { x: 1.9, y: -0.1, z: 0.1, ry: -0.35, title: "Reminder", sub: "Will sync later", state: "offline" },
  ];
  const phoneGeo = extrude(roundedShape(1.05, 2.0, 0.18), 0.1, 0.03);
  const screenGeo = new ShapeGeometry(roundedShape(0.93, 1.88, 0.13));
  // ShapeGeometry UVs follow shape coordinates; normalise to 0..1.
  {
    const uv = screenGeo.getAttribute("uv");
    for (let i = 0; i < uv.count; i++) uv.setXY(i, (uv.getX(i) + 0.465) / 0.93, (uv.getY(i) + 0.94) / 1.88);
  }
  phoneDefs.forEach((d, i) => {
    const p = new Group();
    p.add(new Mesh(phoneGeo, mats.phone));
    const scr = new Mesh(screenGeo, new MeshBasicMaterial({ map: screenTexture(d.title, d.sub, d.state) }));
    scr.position.z = 0.095;
    p.add(scr);
    p.position.set(d.x, d.y, d.z);
    p.rotation.y = d.ry;
    p.userData = { baseY: d.y, phase: i * 1.7, baseRy: d.ry };
    stationGroups[1].add(p);
    phones.push(p);

    // pulse ring on each phone
    const ring = new Mesh(
      new RingGeometry(0.6, 0.64, 48),
      new MeshBasicMaterial({
        color: d.state === "offline" ? C.sage : C.coral,
        transparent: true,
        opacity: 0.5,
        depthWrite: false,
        side: DoubleSide,
      })
    );
    ring.position.set(d.x, d.y + 0.2, d.z - 0.1);
    ring.userData = { phase: i * 0.9 };
    stationGroups[1].add(ring);
    pulses.push(ring);

    // link to hub: solid when online, dashed + dim when offline
    const pts = [new Vector3(d.x, d.y, d.z - 0.05), new Vector3(0, -0.4, -1.2)];
    const lg = new BufferGeometry().setFromPoints(pts);
    const lm =
      d.state === "offline"
        ? new LineDashedMaterial({ color: C.sage, dashSize: 0.12, gapSize: 0.14, transparent: true, opacity: 0.7 })
        : new LineDashedMaterial({ color: C.coral, dashSize: 10, gapSize: 0, transparent: true, opacity: 0.8 });
    const line = new Line(lg, lm);
    line.computeLineDistances();
    stationGroups[1].add(line);
  });

  // Station 2: reviewed prescription + inventory.
  const doc = new Group();
  const sheet = new Mesh(extrude(roundedShape(1.9, 2.5, 0.12), 0.06, 0.02), mats.paper);
  doc.add(sheet);
  [0.85, 0.45, 0.1, -0.25].forEach((y, i) => {
    const w = [1.3, 1.1, 1.3, 0.8][i];
    const l = new Mesh(new BoxGeometry(w, 0.1, 0.03), mats.ink);
    l.position.set(-0.95 + 0.3 + w / 2 - 0.0, y, 0.07);
    l.position.x = -0.65 + w / 2;
    doc.add(l);
  });
  const uncertain = new Mesh(new BoxGeometry(0.9, 0.16, 0.03), mats.amber);
  uncertain.position.set(-0.2, -0.62, 0.07);
  doc.add(uncertain);
  const badge = new Mesh(new SphereGeometry(0.4, 28, 20), mats.sage);
  badge.scale.z = 0.35;
  badge.position.set(0.55, -0.98, 0.14);
  doc.add(badge);
  const tick = new Mesh(
    new TubeGeometry(
      new CatmullRomCurve3([new Vector3(-0.17, 0.0, 0), new Vector3(-0.04, -0.13, 0), new Vector3(0.2, 0.14, 0)], false, "catmullrom", 0.1),
      16,
      0.035,
      8,
      false
    ),
    mats.cream
  );
  tick.position.set(0.55, -0.98, 0.3);
  doc.add(tick);
  doc.position.set(-1.6, 0.35, 0);
  doc.rotation.y = 0.3;
  doc.userData.baseY = 0.35;
  stationGroups[2].add(doc);

  const shelf = new Group();
  const bars = [];
  [0.7, 1.15, 0.45].forEach((h, i) => {
    const bottle = new Mesh(new CylinderGeometry(0.32, 0.32, h + 0.5, 28), mats.glass);
    bottle.position.set(i * 0.85, (h + 0.5) / 2 - 1.2, 0);
    shelf.add(bottle);
    const cap = new Mesh(new CylinderGeometry(0.3, 0.3, 0.14, 28), mats.cream);
    cap.position.set(i * 0.85, h + 0.5 - 1.2 + 0.07, 0);
    shelf.add(cap);
    const bar = new Mesh(new BoxGeometry(0.22, 1, 0.12), i === 2 ? new MeshStandardMaterial({ color: C.coral, roughness: 0.5, emissive: 0x7a2b1a, emissiveIntensity: 0.5 }) : mats.sage);
    bar.userData = { h: [1.0, 0.6, 0.28][i], x: i * 0.28 };
    bar.position.set(i * 0.28 - 0.1, -1.2, 0.8);
    shelf.add(bar);
    bars.push(bar);
  });
  shelf.position.set(0.95, -0.2, -0.2);
  shelf.rotation.y = -0.28;
  stationGroups[2].add(shelf);
  const shelfBase = new Mesh(new CylinderGeometry(1.7, 1.8, 0.1, 48), mats.slab);
  shelfBase.material = new MeshStandardMaterial({ color: C.plumDark, roughness: 0.7, transparent: true, opacity: 0.5 });
  shelfBase.position.set(-0.2, -1.65, 0);
  stationGroups[2].add(shelfBase);

  // Station 3: home again, welcoming.
  const house3 = makeHouse(true);
  house3.scale.setScalar(1.1);
  stationGroups[3].add(house3);
  const door = new Mesh(
    extrude(roundedShape(0.62, 1.0, 0.31), 0.04, 0.01),
    new MeshBasicMaterial({ color: 0xffc58f })
  );
  door.position.set(0, -2.1, 0.55);
  stationGroups[3].add(door);
  addGlow(stationGroups[3], 0, -2.1, 0.5, 3.2, 0xffb070);
  const mat = new Mesh(
    new CylinderGeometry(1.1, 1.2, 0.08, 40),
    new MeshStandardMaterial({ color: C.plumDark, roughness: 0.7, transparent: true, opacity: 0.55 })
  );
  mat.position.set(0, -2.65, 1.0);
  stationGroups[3].add(mat);

  // Warm point lights at the two hearths.
  const hearthLights = [S[0], S[3]].map((p) => {
    const l = new PointLight(0xff9a70, 60, 14, 2);
    l.position.set(p.x, p.y, p.z + 2.2);
    scene.add(l);
    return l;
  });

  // ------------------------------------------------------------ flow path
  const flowPath = new CatmullRomCurve3(
    [
      new Vector3(-2.5, -2.2, 4),
      new Vector3(0, -2.3, 1.2),
      new Vector3(2.6, -1.6, -6),
      new Vector3(5.2, -2.0, -13),
      new Vector3(0.6, -1.9, -19.5),
      new Vector3(-5.2, -2.1, -26),
      new Vector3(-2.2, -1.9, -32.5),
      new Vector3(0, -2.1, -39),
    ],
    false,
    "catmullrom",
    0.5
  );
  const tube = new Mesh(
    new TubeGeometry(flowPath, 260, 0.03, 8, false),
    new MeshBasicMaterial({ color: C.coral, transparent: true, opacity: 0.55 })
  );
  scene.add(tube);

  // ----------------------------------------------------- floating capsules
  const CAPS = 54;
  const capMesh = new InstancedMesh(
    capsuleGeometry(),
    new MeshStandardMaterial({ vertexColors: true, roughness: 0.35, metalness: 0.05 }),
    CAPS
  );
  capMesh.frustumCulled = false;
  scene.add(capMesh);
  const capData = [];
  const tints = [C.coral, C.amber, C.cream, C.sage, 0xb98ac4].map((h) => new Color(h));
  const rnd = (() => {
    let s = 7;
    return () => ((s = (s * 16807) % 2147483647) - 1) / 2147483646;
  })();
  for (let i = 0; i < CAPS; i++) {
    const rider = i < 16; // these travel along the flow path
    const d = {
      rider,
      u: rnd(),
      speed: 0.012 + rnd() * 0.014,
      off: new Vector3((rnd() - 0.5) * 2.4, 0.2 + rnd() * 2.6, (rnd() - 0.5) * 2),
      phase: rnd() * 6.28,
      spin: new Vector3(rnd() - 0.5, rnd() - 0.5, rnd() - 0.5).multiplyScalar(0.9),
      scale: 0.7 + rnd() * 0.8,
      base: new Vector3(),
    };
    if (!rider) {
      const t = rnd();
      d.base.copy(flowPath.getPointAt(t));
      d.base.add(new Vector3((rnd() - 0.5) * 7, 0.6 + rnd() * 3.4, (rnd() - 0.5) * 4));
    }
    capData.push(d);
    capMesh.setColorAt(i, tints[i % tints.length]);
  }
  capMesh.instanceColor.needsUpdate = true;

  const TABS = 18;
  const tabMesh = new InstancedMesh(
    new CylinderGeometry(0.17, 0.17, 0.07, 24),
    new MeshStandardMaterial({ roughness: 0.45 }),
    TABS
  );
  tabMesh.frustumCulled = false;
  scene.add(tabMesh);
  const tabData = [];
  for (let i = 0; i < TABS; i++) {
    const base = flowPath.getPointAt(rnd()).add(new Vector3((rnd() - 0.5) * 8, 0.3 + rnd() * 3.6, (rnd() - 0.5) * 4));
    tabData.push({ base, phase: rnd() * 6.28, spin: rnd() + 0.3, scale: 0.7 + rnd() * 0.7 });
    tabMesh.setColorAt(i, i % 2 ? tints[2] : tints[3]);
  }
  tabMesh.instanceColor.needsUpdate = true;

  // dust
  const DUST = 220;
  const dustPos = new Float32Array(DUST * 3);
  for (let i = 0; i < DUST; i++) {
    const p = flowPath.getPointAt(rnd());
    dustPos[i * 3] = p.x + (rnd() - 0.5) * 14;
    dustPos[i * 3 + 1] = p.y + rnd() * 8 - 1;
    dustPos[i * 3 + 2] = p.z + (rnd() - 0.5) * 8;
  }
  const dustGeo = new BufferGeometry();
  dustGeo.setAttribute("position", new BufferAttribute(dustPos, 3));
  const dustMat = new PointsMaterial({
    color: C.amber,
    size: 0.07,
    transparent: true,
    opacity: 0.75,
    depthWrite: false,
    blending: AdditiveBlending,
  });
  const dust = new Points(dustGeo, dustMat);
  scene.add(dust);

  // ---------------------------------------------------------- theme sync
  function applyScheme() {
    const dark = isDark();
    mats.house.color.setHex(dark ? C.plumLight : C.plum);
    mats.slab.color.setHex(dark ? 0x5a3d66 : C.plumDark);
    mats.phone.color.setHex(dark ? 0x4a2f55 : C.plumDark);
    mats.ink.color.setHex(C.plum);
    hemi.intensity = dark ? 1.0 : 1.2;
    sun.intensity = dark ? 2.4 : 2.0;
    hearthLights.forEach((l) => (l.intensity = dark ? 90 : 55));
    const blend = dark ? AdditiveBlending : NormalBlending;
    glowMats.forEach((m) => {
      m.blending = blend;
      m.opacity = dark ? 0.9 : 0.55;
      m.needsUpdate = true;
    });
    dustMat.blending = blend;
    dustMat.color.setHex(dark ? C.amber : 0xc9743a);
    dustMat.needsUpdate = true;
    tube.material.opacity = dark ? 0.6 : 0.5;
    scheduleRender();
  }
  new MutationObserver(applyScheme).observe(body, { attributes: true, attributeFilter: ["data-md-color-scheme"] });

  // ------------------------------------------------------------ camera rig
  let camCurve;
  let lookCurve;
  let viewW = 1;
  let viewH = 1;
  let sideX = 0; // desktop: shift scene right/left of the text card
  let shiftY = 0; // mobile: shift scene above the text card

  function buildRig() {
    const aspect = viewW / viewH;
    const dist = 11 + (aspect < 1 ? (1 / aspect - 1) * 3.4 : 0);
    camera.fov = aspect < 1 ? 46 : 38;
    camera.aspect = aspect;
    const pts = S.map((p, i) => new Vector3(p.x * 0.75 + (i % 2 ? -0.4 : 0.4), p.y + 0.5, p.z + dist));
    camCurve = new CatmullRomCurve3(pts, false, "catmullrom", 0.5);
    lookCurve = new CatmullRomCurve3(S.map((p) => p.clone().add(new Vector3(0, 0.1, 0))), false, "catmullrom", 0.5);
    sideX = viewW >= 960 ? 0.21 : 0;
    shiftY = viewW >= 960 ? 0 : 0.2;
  }

  function resize() {
    const r = stage.getBoundingClientRect();
    viewW = Math.max(1, Math.round(r.width));
    viewH = Math.max(1, Math.round(r.height));
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(viewW, viewH, false);
    buildRig();
    scheduleRender();
  }

  // Which side the scene sits on for each station: +1 right (text left).
  const sides = stations.map((el) => (el.classList.contains("dh-station--right") ? -1 : 1));

  // ----------------------------------------------------------- scroll state
  let targetIdx = 0;
  let curIdx = 0;
  const nav = Array.from(document.querySelectorAll(".dh-flow-nav a"));
  let activeNav = -1;

  function readScroll() {
    const y = window.innerHeight * 0.5;
    const centers = stations.map((el) => {
      const r = el.getBoundingClientRect();
      return r.top + r.height / 2;
    });
    const n = centers.length;
    if (y <= centers[0]) return 0;
    if (y >= centers[n - 1]) return n - 1;
    for (let i = 0; i < n - 1; i++) {
      if (y >= centers[i] && y < centers[i + 1]) return i + (y - centers[i]) / (centers[i + 1] - centers[i]);
    }
    return n - 1;
  }

  const smooth = (a, b, x) => {
    const t = MathUtils.clamp((x - a) / (b - a), 0, 1);
    return t * t * (3 - 2 * t);
  };

  // ---------------------------------------------------------------- pointer
  const pointer = { x: 0, y: 0, tx: 0, ty: 0 };
  window.addEventListener(
    "pointermove",
    (e) => {
      pointer.tx = (e.clientX / window.innerWidth - 0.5) * 2;
      pointer.ty = (e.clientY / window.innerHeight - 0.5) * 2;
    },
    { passive: true }
  );

  // ----------------------------------------------------------------- frame
  const dummy = new Object3D();
  const tmpV = new Vector3();
  const look = new Vector3();
  const camPos = new Vector3();
  let clock = 0;
  let last = performance.now();
  let raf = 0;
  let visible = true; // story on screen
  let pageVisible = !document.hidden;
  let revealed = false;

  function update(dt) {
    if (!reduced) clock += dt;
    const t = reduced ? 0.8 : clock;

    targetIdx = readScroll();
    if (reduced) {
      curIdx = targetIdx;
      pointer.x = pointer.y = 0;
    } else {
      curIdx += (targetIdx - curIdx) * (1 - Math.exp(-dt * 4.5));
      pointer.x += (pointer.tx - pointer.x) * (1 - Math.exp(-dt * 3));
      pointer.y += (pointer.ty - pointer.y) * (1 - Math.exp(-dt * 3));
    }

    // camera along the path, dwelling at stations
    const n = S.length - 1;
    const i = Math.min(n - 1, Math.floor(curIdx));
    const frac = curIdx - i;
    const u = (i + smooth(0.18, 0.82, frac)) / n;
    camCurve.getPoint(Math.min(1, u), camPos);
    lookCurve.getPoint(Math.min(1, u), look);
    camPos.x += pointer.x * 0.55;
    camPos.y -= pointer.y * 0.3;
    camera.position.copy(camPos);
    camera.lookAt(look);

    // text-side framing offset
    const sA = sides[Math.min(sides.length - 1, i)];
    const sB = sides[Math.min(sides.length - 1, i + 1)];
    const side = sA + (sB - sA) * smooth(0.3, 0.7, frac);
    camera.setViewOffset(viewW, viewH, -side * sideX * viewW, shiftY * viewH, viewW, viewH);
    camera.updateProjectionMatrix();

    // idle motion
    const pulse = 0.5 + 0.5 * Math.sin(t * 1.7);
    [house0, house3].forEach((h, k) => {
      const { heart, glow, cap } = h.userData;
      mats.heart.emissiveIntensity = 0.75 + 0.35 * pulse;
      heart.scale.setScalar(0.78 + 0.035 * Math.sin(t * 1.7 + k));
      glow.scale.setScalar(glow.userData.base * (0.94 + 0.08 * pulse));
      cap.position.y = -0.05 + Math.sin(t * 1.1 + k) * 0.04;
      h.rotation.y = Math.sin(t * 0.35 + k) * 0.12;
    });
    hearthLights.forEach((l, k) => (l.intensity = (isDark() ? 80 : 50) + 14 * Math.sin(t * 2.1 + k * 2)));
    server.rotation.y = Math.sin(t * 0.4) * 0.1;

    phones.forEach((p) => {
      const d = p.userData;
      p.position.y = d.baseY + Math.sin(t * 0.9 + d.phase) * 0.1;
      p.rotation.y = d.baseRy + Math.sin(t * 0.6 + d.phase) * 0.08;
    });
    pulses.forEach((r) => {
      const k = (t * 0.45 + r.userData.phase) % 1;
      r.scale.setScalar(0.6 + k * 1.2);
      r.material.opacity = 0.5 * (1 - k);
    });
    doc.position.y = doc.userData.baseY + Math.sin(t * 0.8) * 0.08;
    doc.rotation.y = 0.3 + Math.sin(t * 0.5) * 0.06;
    bars.forEach((b, k) => {
      const h = b.userData.h * (0.94 + 0.06 * Math.sin(t * 1.3 + k));
      b.scale.y = h * 1.4;
      b.position.y = -1.2 + (h * 1.4) / 2;
    });

    for (let k = 0; k < CAPS; k++) {
      const d = capData[k];
      if (d.rider) {
        const uu = (((d.u + t * d.speed) % 1) + 1) % 1;
        flowPath.getPointAt(uu, tmpV);
        dummy.position.copy(tmpV).add(d.off);
        dummy.position.y = tmpV.y + 0.35 + (d.off.y - 1) * 0.4 + Math.sin(t * 1.2 + d.phase) * 0.15;
      } else {
        dummy.position.copy(d.base);
        dummy.position.y += Math.sin(t * 0.7 + d.phase) * 0.22;
        dummy.position.x += Math.cos(t * 0.5 + d.phase) * 0.12;
      }
      dummy.rotation.set(d.phase + t * d.spin.x, t * d.spin.y, 0.6 + t * d.spin.z * 0.5);
      dummy.scale.setScalar(d.scale);
      dummy.updateMatrix();
      capMesh.setMatrixAt(k, dummy.matrix);
    }
    capMesh.instanceMatrix.needsUpdate = true;
    for (let k = 0; k < TABS; k++) {
      const d = tabData[k];
      dummy.position.copy(d.base);
      dummy.position.y += Math.sin(t * 0.6 + d.phase) * 0.2;
      dummy.rotation.set(t * 0.4 * d.spin + d.phase, t * 0.3 * d.spin, 0);
      dummy.scale.setScalar(d.scale);
      dummy.updateMatrix();
      tabMesh.setMatrixAt(k, dummy.matrix);
    }
    tabMesh.instanceMatrix.needsUpdate = true;
    dust.rotation.y = Math.sin(t * 0.05) * 0.03;

    // nav dots
    const a = Math.round(curIdx);
    if (a !== activeNav) {
      activeNav = a;
      nav.forEach((el, k) => (k === a ? el.setAttribute("aria-current", "step") : el.removeAttribute("aria-current")));
    }
  }

  function frame(now) {
    raf = 0;
    if (!visible || !pageVisible) return;
    const dt = MathUtils.clamp((now - last) / 1000, 0, 0.05);
    last = now;
    update(dt);
    renderer.render(scene, camera);
    if (!revealed) {
      revealed = true;
      root.classList.add("dh-3d");
    }
    if (!reduced) scheduleRender();
  }

  function scheduleRender() {
    if (!raf && visible && pageVisible) {
      last = performance.now();
      raf = requestAnimationFrame(frame);
    }
  }

  // ------------------------------------------------------------- listeners
  window.addEventListener("scroll", scheduleRender, { passive: true });
  window.addEventListener("resize", resize);
  new ResizeObserver(resize).observe(stage);
  document.addEventListener("visibilitychange", () => {
    pageVisible = !document.hidden;
    if (pageVisible) scheduleRender();
  });
  reduceMq.addEventListener("change", (e) => {
    reduced = e.matches;
    scheduleRender();
  });
  new IntersectionObserver(
    (entries) => {
      visible = entries[0].isIntersecting;
      stage.classList.toggle("dh-stage--off", !visible);
      if (visible) scheduleRender();
    },
    { threshold: 0 }
  ).observe(flow);

  canvas.addEventListener("webglcontextlost", (e) => {
    e.preventDefault();
    fail("WebGL context lost");
    visible = false;
  });
  canvas.addEventListener("webglcontextrestored", () => {
    visible = true;
    revealed = false;
    scheduleRender();
  });

  applyScheme();
  resize();
}

main();
