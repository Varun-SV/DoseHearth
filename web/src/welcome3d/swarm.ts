/**
 * The moving cloud around the hearth: floating capsules and tablets, rising
 * embers and distant stars. Positions are computed analytically from time so
 * a reduced-motion still frame is just `update` called once at a fixed time.
 */

import {
  AdditiveBlending,
  BufferAttribute,
  BufferGeometry,
  Color,
  Float32BufferAttribute,
  Group,
  LatheGeometry,
  MathUtils,
  Mesh,
  MeshStandardMaterial,
  Points,
  PointsMaterial,
  SphereGeometry,
  Vector3,
  type Texture,
} from "three";
import type { Own } from "./own";
import { PALETTE, capsuleProfile } from "./parts";

/** Deterministic pseudo-random numbers so the composition is identical every visit. */
export function seededRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/* -------------------------------------------------------------------------- */

interface Pill {
  mesh: Mesh;
  baseScale: number;
  /** Vertical squash: tablets are flat discs, capsules are not. */
  flat: number;
  phase: number;
  speed: number;
  radius: number;
  height: number;
  bob: number;
  bobSpeed: number;
  tumble: Vector3;
  ringPhase: number;
  ringRadius: number;
  ringHeight: number;
}

export interface Pills {
  group: Group;
  update(time: number, dt: number, ringMix: number, speed: number, camera: Vector3): void;
}

const CAPSULE_COLOURS: ReadonlyArray<readonly [number, number]> = [
  [PALETTE.violet, PALETTE.ivory],
  [PALETTE.orange, PALETTE.ivory],
  [PALETTE.mint, PALETTE.ivory],
  [PALETTE.blue, PALETTE.ivory],
];

function twoToneCapsule(top: number, bottom: number): LatheGeometry {
  const geometry = new LatheGeometry(capsuleProfile(0.14, 0.36, 6, true), 18);
  const position = geometry.getAttribute("position");
  const colors = new Float32Array(position.count * 3);
  const a = new Color(top);
  const b = new Color(bottom);
  for (let i = 0; i < position.count; i += 1) {
    (position.getY(i) >= 0 ? a : b).toArray(colors, i * 3);
  }
  geometry.setAttribute("color", new BufferAttribute(colors, 3));
  return geometry;
}

export function buildPills(own: Own, count = 30): Pills {
  const random = seededRandom(0xd05e);
  const group = new Group();

  const capsuleGeometries = CAPSULE_COLOURS.map(([top, bottom]) => own.add(twoToneCapsule(top, bottom)));
  const capsuleMaterial = own.add(
    new MeshStandardMaterial({ vertexColors: true, roughness: 0.28, metalness: 0.05 }),
  );
  const tabletGeometry = own.add(new SphereGeometry(0.2, 24, 12));
  const tabletMaterials = [PALETTE.ivory, 0xf5c9b0].map((color) =>
    own.add(new MeshStandardMaterial({ color, roughness: 0.35, metalness: 0.02 })),
  );

  const pills: Pill[] = [];
  for (let i = 0; i < count; i += 1) {
    const tablet = i % 5 === 4;
    const mesh = tablet
      ? new Mesh(tabletGeometry, tabletMaterials[i % tabletMaterials.length])
      : new Mesh(capsuleGeometries[i % capsuleGeometries.length], capsuleMaterial);
    const baseScale = 0.62 + random() * 0.45;
    mesh.rotation.set(random() * Math.PI, random() * Math.PI, random() * Math.PI);
    group.add(mesh);
    pills.push({
      mesh,
      baseScale,
      flat: tablet ? 0.42 : 1,
      phase: random() * Math.PI * 2,
      speed: (0.05 + random() * 0.1) * (random() < 0.5 ? -1 : 1),
      radius: 3.9 + random() * 1.7,
      height: -1.4 + random() * 4.4,
      bob: 0.12 + random() * 0.3,
      bobSpeed: 0.4 + random() * 0.7,
      tumble: new Vector3((random() - 0.5) * 1.2, (random() - 0.5) * 1.2, (random() - 0.5) * 1.2),
      ringPhase: (i / count) * Math.PI * 2,
      ringRadius: 3.95 + (i % 3) * 0.28,
      ringHeight: -0.3 + ((i % 4) - 1.5) * 0.45,
    });
  }

  const wide = new Vector3();
  const ring = new Vector3();

  return {
    group,
    update(time, dt, ringMix, speed, camera) {
      for (const pill of pills) {
        const angle = pill.phase + time * pill.speed * speed;
        wide.set(
          Math.cos(angle) * pill.radius,
          pill.height + Math.sin(time * pill.bobSpeed + pill.phase) * pill.bob,
          Math.sin(angle) * pill.radius * 0.85,
        );
        const ringAngle = pill.ringPhase + time * 0.22 * speed;
        ring.set(
          Math.cos(ringAngle) * pill.ringRadius,
          pill.ringHeight + Math.sin(time * pill.bobSpeed + pill.phase) * 0.08,
          Math.sin(ringAngle) * pill.ringRadius,
        );
        pill.mesh.position.lerpVectors(wide, ring, ringMix);
        pill.mesh.rotation.x += pill.tumble.x * dt;
        pill.mesh.rotation.y += pill.tumble.y * dt;
        pill.mesh.rotation.z += pill.tumble.z * dt;

        // Capsules that drift close to the lens shrink away rather than
        // swelling into a blur in front of the form.
        const distance = pill.mesh.position.distanceTo(camera);
        const near = MathUtils.smoothstep(distance, 2.4, 5.2);
        const scale = pill.baseScale * (0.001 + near * 0.999);
        pill.mesh.scale.set(scale, scale * pill.flat, scale);
      }
    },
  };
}

/* -------------------------------------------------------------------------- */

export interface Embers {
  points: Points;
  /** Brighten and launch a few extra embers. */
  burst(): void;
  update(time: number, dt: number, strength: number, mouth: Vector3, chimney: Vector3): void;
}

export function buildEmbers(own: Own, glow: Texture, count = 70): Embers {
  const random = seededRandom(0xe3be);
  const positions = new Float32Array(count * 3);
  const colors = new Float32Array(count * 3);
  const life = new Float32Array(count);
  const rate = new Float32Array(count);
  const fromChimney = new Uint8Array(count);
  const spread = new Float32Array(count * 3);

  const respawn = (i: number) => {
    life[i] = 0;
    rate[i] = 0.12 + random() * 0.22;
    fromChimney[i] = random() < 0.35 ? 1 : 0;
    spread[i * 3] = (random() - 0.5) * 0.5;
    spread[i * 3 + 1] = 0.9 + random() * 1.6;
    spread[i * 3 + 2] = (random() - 0.5) * 0.4;
  };
  for (let i = 0; i < count; i += 1) {
    respawn(i);
    life[i] = random();
  }

  const geometry = own.add(new BufferGeometry());
  geometry.setAttribute("position", new Float32BufferAttribute(positions, 3));
  geometry.setAttribute("color", new Float32BufferAttribute(colors, 3));
  const positionAttribute = geometry.getAttribute("position") as BufferAttribute;
  const colorAttribute = geometry.getAttribute("color") as BufferAttribute;

  const material = own.add(
    new PointsMaterial({
      size: 0.16,
      map: glow,
      vertexColors: true,
      transparent: true,
      blending: AdditiveBlending,
      depthWrite: false,
      fog: false,
    }),
  );
  const points = new Points(geometry, material);
  points.frustumCulled = false;

  const hot = new Color(0xffc46b);
  const cool = new Color(0xff5a2b);
  const mix = new Color();
  let queued = 0;

  return {
    points,
    burst() {
      queued = Math.min(queued + 7, 14);
    },
    update(time, dt, strength, mouth, chimney) {
      for (let i = 0; i < count; i += 1) {
        life[i] += dt * rate[i] * (0.7 + strength * 0.5);
        if (queued > 0 && life[i] > 0.45) {
          respawn(i);
          queued -= 1;
        }
        if (life[i] >= 1) respawn(i);
        const t = life[i];
        const source = fromChimney[i] ? chimney : mouth;
        const sway = Math.sin(time * 1.3 + i * 1.7) * 0.18 * t;
        positions[i * 3] = source.x + spread[i * 3] * t + sway;
        positions[i * 3 + 1] = source.y + spread[i * 3 + 1] * t * (fromChimney[i] ? 1.5 : 1);
        positions[i * 3 + 2] = source.z + 0.2 + spread[i * 3 + 2] * t;
        // Additive blending: fading toward black fades the ember out.
        const fade = Math.pow(1 - t, 1.5) * Math.min(1, t * 8) * Math.min(1.3, 0.55 + strength * 0.45);
        mix.copy(hot).lerp(cool, t);
        colors[i * 3] = mix.r * fade;
        colors[i * 3 + 1] = mix.g * fade;
        colors[i * 3 + 2] = mix.b * fade;
      }
      positionAttribute.needsUpdate = true;
      colorAttribute.needsUpdate = true;
    },
  };
}

/* -------------------------------------------------------------------------- */

export function buildStars(own: Own, glow: Texture, count = 150): Points {
  const random = seededRandom(0x57a2);
  const positions = new Float32Array(count * 3);
  for (let i = 0; i < count; i += 1) {
    const theta = random() * Math.PI * 2;
    const phi = Math.acos(2 * random() - 1);
    const radius = 26 + random() * 14;
    positions[i * 3] = Math.sin(phi) * Math.cos(theta) * radius;
    positions[i * 3 + 1] = Math.abs(Math.cos(phi)) * radius * 0.7 + 1;
    positions[i * 3 + 2] = Math.sin(phi) * Math.sin(theta) * radius - 6;
  }
  const geometry = own.add(new BufferGeometry());
  geometry.setAttribute("position", new Float32BufferAttribute(positions, 3));
  const material = own.add(
    new PointsMaterial({
      size: 0.24,
      map: glow,
      color: 0xcfc6ff,
      transparent: true,
      opacity: 0.7,
      blending: AdditiveBlending,
      depthWrite: false,
      fog: false,
    }),
  );
  return new Points(geometry, material);
}
