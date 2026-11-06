/**
 * The fixed furniture of the welcome scene: platform, hearth house, the little
 * household figures and the padlock. Each builder returns the object plus a
 * small `update` handle so the render loop can animate it without knowing how
 * it is made.
 */

import {
  AdditiveBlending,
  BoxGeometry,
  BufferAttribute,
  Color,
  CircleGeometry,
  CurvePath,
  CylinderGeometry,
  ExtrudeGeometry,
  Group,
  LatheGeometry,
  LineCurve3,
  MathUtils,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Path,
  PlaneGeometry,
  Shape,
  SphereGeometry,
  TorusGeometry,
  TubeGeometry,
  Vector2,
  Vector3,
  type Texture,
} from "three";
import type { Own } from "./own";

/** Palette taken from the app stylesheet (--violet, --orange, --mint, --blue). */
export const PALETTE = {
  violet: 0x8572ee,
  violetDeep: 0x2c2656,
  violetRim: 0x8f7bff,
  orange: 0xe67c3c,
  orangeSoft: 0xf2a270,
  mint: 0x57c49f,
  blue: 0x67a5e3,
  ivory: 0xf3f0ff,
  ember: 0xff8a4a,
} as const;

/** Top of the platform; everything stands on this plane. */
export const FLOOR_Y = -1.2;

/** Radius of the circle the figures and padlock stand on. */
export const STAND_RADIUS = 2.6;

function additiveBasic(own: Own, color: number, opacity: number, map?: Texture): MeshBasicMaterial {
  return own.add(
    new MeshBasicMaterial({
      color,
      map: map ?? null,
      transparent: true,
      opacity,
      blending: AdditiveBlending,
      depthWrite: false,
      fog: false,
    }),
  );
}

/* -------------------------------------------------------------------------- */

export interface Platform {
  group: Group;
  /** Warm light pooling on the platform top. */
  pool: MeshBasicMaterial;
}

export function buildPlatform(own: Own, glow: Texture): Platform {
  const group = new Group();

  const slab = new Mesh(
    own.add(new CylinderGeometry(3.5, 3.72, 0.24, 72)),
    own.add(new MeshStandardMaterial({ color: 0x1f1b3a, roughness: 0.5, metalness: 0.35 })),
  );
  slab.position.y = FLOOR_Y - 0.12;
  group.add(slab);

  const pool = additiveBasic(own, 0xff8a4a, 0.5, glow);
  const poolMesh = new Mesh(own.add(new CircleGeometry(4.2, 64)), pool);
  poolMesh.rotation.x = -Math.PI / 2;
  poolMesh.position.y = FLOOR_Y + 0.012;
  group.add(poolMesh);

  const rim = new Mesh(
    own.add(new TorusGeometry(3.5, 0.03, 8, 128)),
    additiveBasic(own, PALETTE.violetRim, 0.85),
  );
  rim.rotation.x = Math.PI / 2;
  rim.position.y = FLOOR_Y + 0.005;
  group.add(rim);

  const inner = new Mesh(
    own.add(new TorusGeometry(STAND_RADIUS, 0.012, 6, 128)),
    additiveBasic(own, PALETTE.violet, 0.35),
  );
  inner.rotation.x = Math.PI / 2;
  inner.position.y = FLOOR_Y + 0.006;
  group.add(inner);

  return { group, pool };
}

/* -------------------------------------------------------------------------- */

interface Flame {
  mesh: Mesh;
  width: number;
  height: number;
}

export interface Hearth {
  group: Group;
  /** World-space spot where embers leave the fire. */
  mouth: Vector3;
  /** World-space spot where embers leave the chimney. */
  chimney: Vector3;
  update(time: number, strength: number): void;
}

function teardropGeometry(): LatheGeometry {
  const profile: Vector2[] = [];
  const steps = 18;
  for (let i = 0; i <= steps; i += 1) {
    const t = i / steps;
    const radius = Math.sin(Math.PI * Math.pow(t, 0.7)) * 0.5 * (1 - 0.35 * t);
    profile.push(new Vector2(Math.max(radius, 0.0001), t));
  }
  return new LatheGeometry(profile, 20);
}

export function buildHearth(own: Own): Hearth {
  const group = new Group();

  // House silhouette with an arched opening for the fire.
  const outline: Array<[number, number]> = [
    [-1.1, -1.1],
    [1.1, -1.1],
    [1.1, 0.45],
    [0, 1.55],
    [-1.1, 0.45],
  ];
  const shape = new Shape();
  outline.forEach(([x, y], index) => (index === 0 ? shape.moveTo(x, y) : shape.lineTo(x, y)));
  shape.closePath();

  const opening = new Path();
  opening.moveTo(-0.42, -0.98);
  opening.lineTo(0.42, -0.98);
  opening.lineTo(0.42, -0.05);
  opening.absarc(0, -0.05, 0.42, 0, Math.PI, false);
  opening.lineTo(-0.42, -0.98);
  shape.holes.push(opening);

  const houseGeometry = own.add(
    new ExtrudeGeometry(shape, {
      depth: 0.7,
      bevelEnabled: true,
      bevelThickness: 0.06,
      bevelSize: 0.06,
      bevelSegments: 2,
      curveSegments: 20,
    }),
  );
  houseGeometry.translate(0, 0, -0.35);

  // Walls deep violet, gable warmer, blended over a short band.
  const position = houseGeometry.getAttribute("position");
  const colors = new Float32Array(position.count * 3);
  const wall = new Color(PALETTE.violetDeep);
  const gable = new Color(0x6b3a47);
  const tint = new Color();
  for (let i = 0; i < position.count; i += 1) {
    tint.copy(wall).lerp(gable, MathUtils.smoothstep(position.getY(i), 0.38, 0.52));
    tint.toArray(colors, i * 3);
  }
  houseGeometry.setAttribute("color", new BufferAttribute(colors, 3));

  const house = new Mesh(
    houseGeometry,
    own.add(new MeshStandardMaterial({ vertexColors: true, roughness: 0.58, metalness: 0.12 })),
  );
  group.add(house);

  // Chimney.
  const chimney = new Mesh(
    own.add(new BoxGeometry(0.3, 0.75, 0.3)),
    own.add(new MeshStandardMaterial({ color: 0x3a2a55, roughness: 0.6, metalness: 0.1 })),
  );
  chimney.position.set(0.62, 1.15, -0.05);
  group.add(chimney);

  // Glowing roof/house outline, a thin tube just in front of the face.
  const path = new CurvePath<Vector3>();
  outline.forEach(([x, y], index) => {
    const [nx, ny] = outline[(index + 1) % outline.length];
    path.add(new LineCurve3(new Vector3(x, y, 0.45), new Vector3(nx, ny, 0.45)));
  });
  const edge = new Mesh(
    own.add(new TubeGeometry(path, 160, 0.028, 8, true)),
    own.add(new MeshBasicMaterial({ color: 0xffb98a, toneMapped: false })),
  );
  group.add(edge);

  // Two warm windows.
  const windowMaterial = own.add(new MeshBasicMaterial({ color: 0xffc98f }));
  const windowGeometry = own.add(new PlaneGeometry(0.28, 0.3));
  [-0.78, 0.78].forEach((x) => {
    const pane = new Mesh(windowGeometry, windowMaterial);
    pane.position.set(x, -0.1, 0.43);
    group.add(pane);
  });

  // Hot backing seen through the opening, logs, and layered flames.
  const backing = new Mesh(
    own.add(new PlaneGeometry(0.95, 1.5)),
    own.add(new MeshBasicMaterial({ color: 0xff6a2a })),
  );
  backing.position.set(0, -0.4, -0.3);
  group.add(backing);

  const logGeometry = own.add(new CylinderGeometry(0.065, 0.075, 0.66, 10));
  const logMaterial = own.add(
    new MeshStandardMaterial({ color: 0x3b2318, emissive: 0x2a0d00, roughness: 0.9 }),
  );
  [0.28, -0.28].forEach((angle) => {
    const log = new Mesh(logGeometry, logMaterial);
    log.rotation.z = Math.PI / 2 + angle;
    log.position.set(0, -0.96, 0.02);
    group.add(log);
  });

  const flameGeometry = own.add(teardropGeometry());
  const flames: Flame[] = [
    { color: 0xff4d1f, opacity: 0.85, width: 0.62, height: 0.95 },
    { color: 0xff9a3c, opacity: 0.9, width: 0.46, height: 0.7 },
    { color: 0xffe9a8, opacity: 0.95, width: 0.28, height: 0.45 },
  ].map(({ color, opacity, width, height }) => {
    const mesh = new Mesh(
      flameGeometry,
      own.add(
        new MeshBasicMaterial({
          color,
          transparent: true,
          opacity,
          blending: AdditiveBlending,
          depthWrite: false,
        }),
      ),
    );
    mesh.position.set(0, -0.93, 0.03);
    group.add(mesh);
    return { mesh, width, height };
  });

  // The whole house sits so its base meets the platform.
  group.position.y = FLOOR_Y + 1.1;

  return {
    group,
    mouth: new Vector3(0, FLOOR_Y + 0.5, 0.2),
    chimney: new Vector3(0.62, FLOOR_Y + 1.1 + 1.55, -0.05),
    update(time, strength) {
      flames.forEach((flame, index) => {
        const flick = 1 + 0.08 * Math.sin(time * 9 + index * 1.7) + 0.05 * Math.sin(time * 15.3 + index * 3.1);
        const sway = 0.92 + 0.08 * flick;
        flame.mesh.scale.set(flame.width * sway, flame.height * strength * flick, flame.width * sway);
        flame.mesh.rotation.z = Math.sin(time * 2.1 + index) * 0.06;
      });
    },
  };
}

/* -------------------------------------------------------------------------- */

export interface Person {
  group: Group;
  body: MeshStandardMaterial;
  ring: MeshBasicMaterial;
  color: Color;
}

export function buildPerson(own: Own, glow: Texture, color: number): Person {
  const group = new Group();
  const tint = new Color(color);

  const material = own.add(
    new MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 0.1, roughness: 0.4, metalness: 0.05 }),
  );

  const body = new Mesh(own.add(new LatheGeometry(capsuleProfile(0.24, 0.42), 20)), material);
  body.position.y = 0.45;
  group.add(body);

  const head = new Mesh(own.add(new SphereGeometry(0.27, 24, 16)), material);
  head.position.y = 1.12;
  group.add(head);

  const ringMaterial = additiveBasic(own, color, 0, glow);
  const ring = new Mesh(own.add(new CircleGeometry(0.75, 40)), ringMaterial);
  ring.rotation.x = -Math.PI / 2;
  ring.position.y = 0.015;
  group.add(ring);

  return { group, body: material, ring: ringMaterial, color: tint };
}

/** Lathe profile for a capsule standing on Y, with a hard seam at the middle. */
export function capsuleProfile(radius: number, length: number, capSegments = 6, seam = false): Vector2[] {
  const points: Vector2[] = [];
  for (let i = 0; i <= capSegments; i += 1) {
    const angle = -Math.PI / 2 + (Math.PI / 2) * (i / capSegments);
    points.push(new Vector2(Math.max(Math.cos(angle) * radius, 0.0001), -length / 2 + Math.sin(angle) * radius));
  }
  if (seam) points.push(new Vector2(radius, -0.0005), new Vector2(radius, 0.0005));
  for (let i = 0; i <= capSegments; i += 1) {
    const angle = (Math.PI / 2) * (i / capSegments);
    points.push(new Vector2(Math.max(Math.cos(angle) * radius, 0.0001), length / 2 + Math.sin(angle) * radius));
  }
  return points;
}

/* -------------------------------------------------------------------------- */

export interface Padlock {
  group: Group;
  /** Pivot of the shackle; `update` swings it open or shut. */
  update(open: number, glow: number, wiggle: number, time: number): void;
  ring: MeshBasicMaterial;
}

function roundedRect(width: number, height: number, radius: number): Shape {
  const x = -width / 2;
  const y = -height / 2;
  const shape = new Shape();
  shape.moveTo(x + radius, y);
  shape.lineTo(x + width - radius, y);
  shape.quadraticCurveTo(x + width, y, x + width, y + radius);
  shape.lineTo(x + width, y + height - radius);
  shape.quadraticCurveTo(x + width, y + height, x + width - radius, y + height);
  shape.lineTo(x + radius, y + height);
  shape.quadraticCurveTo(x, y + height, x, y + height - radius);
  shape.lineTo(x, y + radius);
  shape.quadraticCurveTo(x, y, x + radius, y);
  return shape;
}

export function buildPadlock(own: Own, glow: Texture): Padlock {
  const group = new Group();

  const pedestal = new Mesh(
    own.add(new CylinderGeometry(0.42, 0.5, 0.26, 36)),
    own.add(new MeshStandardMaterial({ color: 0x241f44, roughness: 0.5, metalness: 0.35 })),
  );
  pedestal.position.y = 0.13;
  group.add(pedestal);

  const ringMaterial = additiveBasic(own, PALETTE.orange, 0, glow);
  const ring = new Mesh(own.add(new CircleGeometry(0.85, 40)), ringMaterial);
  ring.rotation.x = -Math.PI / 2;
  ring.position.y = 0.015;
  group.add(ring);

  const bodyGeometry = own.add(
    new ExtrudeGeometry(roundedRect(0.78, 0.62, 0.12), {
      depth: 0.26,
      bevelEnabled: true,
      bevelThickness: 0.03,
      bevelSize: 0.03,
      bevelSegments: 2,
    }),
  );
  bodyGeometry.translate(0, 0, -0.13);
  const bodyMaterial = own.add(
    new MeshStandardMaterial({ color: PALETTE.orange, emissive: 0x7a3410, emissiveIntensity: 0.3, roughness: 0.38, metalness: 0.3 }),
  );
  const body = new Mesh(bodyGeometry, bodyMaterial);
  body.position.y = 0.26 + 0.34;
  group.add(body);

  // Keyhole.
  const keyMaterial = own.add(new MeshBasicMaterial({ color: 0x1b1530 }));
  const keyDisc = new Mesh(own.add(new CircleGeometry(0.075, 20)), keyMaterial);
  keyDisc.position.set(0, 0.26 + 0.38, 0.17);
  group.add(keyDisc);
  const keySlot = new Mesh(own.add(new BoxGeometry(0.04, 0.14, 0.01)), keyMaterial);
  keySlot.position.set(0, 0.26 + 0.3, 0.17);
  group.add(keySlot);

  // Shackle: a half torus whose right leg is the swing pivot.
  const shackle = new Group();
  const shackleMaterial = own.add(
    new MeshStandardMaterial({ color: 0xd9d6ee, emissive: 0x3a3560, emissiveIntensity: 0.3, roughness: 0.3, metalness: 0.65 }),
  );
  const arc = new Mesh(own.add(new TorusGeometry(0.23, 0.065, 12, 32, Math.PI)), shackleMaterial);
  arc.position.x = -0.23;
  shackle.add(arc);
  const restY = 0.26 + 0.34 + 0.31;
  shackle.position.set(0.23, restY, 0);
  group.add(shackle);

  return {
    group,
    ring: ringMaterial,
    update(open, glowAmount, wiggle, time) {
      shackle.position.y = restY + open * 0.15;
      shackle.rotation.y = open * 1.15 + Math.sin(time * 28) * wiggle * 0.12;
      bodyMaterial.emissiveIntensity = 0.25 + glowAmount * 0.6;
      ringMaterial.opacity = glowAmount * 0.8;
    },
  };
}
