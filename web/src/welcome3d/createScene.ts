/**
 * Builds and drives the welcome scene on a canvas inside `host`.
 *
 * Lifecycle rules this file is responsible for:
 *  - render only while the tab is visible and the scene is not frozen
 *  - cap the device pixel ratio, and back off if the machine cannot keep up
 *  - honour `prefers-reduced-motion` by rendering still frames on demand
 *  - release every GPU resource and listener in `dispose`
 */

import {
  AmbientLight,
  DirectionalLight,
  Fog,
  Group,
  HemisphereLight,
  MathUtils,
  PerspectiveCamera,
  PointLight,
  Scene,
  Sprite,
  SpriteMaterial,
  AdditiveBlending,
  Vector3,
  WebGLRenderer,
} from "three";
import type { SceneStage } from "../welcomeSteps";
import { Own } from "./own";
import { FLOOR_Y, PALETTE, STAND_RADIUS, buildHearth, buildPadlock, buildPerson, buildPlatform } from "./parts";
import {
  STAGE_MOODS,
  STAGE_RIGS,
  damp,
  distanceScaleForAspect,
  pixelRatioFor,
  sceneLiftPx,
  sceneShiftPx,
  type StageMood,
  type Vec3,
} from "./rig";
import { onScenePulse } from "./signals";
import { buildEmbers, buildPills, buildStars } from "./swarm";
import { makeBackdropTexture, makeGlowTexture } from "./textures";

export interface WelcomeSceneOptions {
  stage: SceneStage;
  /** Called once, after the first frame has been drawn. */
  onReady(): void;
  /** Called if the scene can no longer render (context lost for good, an exception in a frame). */
  onFail(error: unknown): void;
}

export interface WelcomeSceneController {
  setStage(stage: SceneStage): void;
  dispose(): void;
}

/** A fixed moment in the animation used for reduced-motion still frames. */
const STILL_TIME = 7.3;

/** Spotlight that follows the camera to whichever figure the step is about. */
const FOCUS: Partial<Record<SceneStage, { offset: Vec3; color: number; intensity: number }>> = {
  you: { offset: [-1.6, 1.4, 3.6], color: 0xcfc4ff, intensity: 16 },
  signin: { offset: [1.6, 1.4, 3.6], color: 0xffd2b0, intensity: 16 },
};

/** Where each figure stands, as an angle around the platform (0 = +x, 90deg = toward the viewer). */
const FIGURE_ANGLES = {
  you: 135,
  lock: 45,
  family: [205, 335, 300],
} as const;

function polar(angleDegrees: number, radius: number): [number, number] {
  const angle = MathUtils.degToRad(angleDegrees);
  return [Math.cos(angle) * radius, Math.sin(angle) * radius];
}

function glowSprite(own: Own, map: SpriteMaterial["map"], color: number, opacity: number): Sprite {
  const material = own.add(
    new SpriteMaterial({ map, color, opacity, transparent: true, blending: AdditiveBlending, depthWrite: false, fog: false }),
  );
  return new Sprite(material);
}

export function createWelcomeScene(host: HTMLElement, options: WelcomeSceneOptions): WelcomeSceneController {
  const own = new Own();
  const view = host.ownerDocument.defaultView ?? window;

  const renderer = new WebGLRenderer({
    antialias: true,
    powerPreference: "low-power",
  });
  const canvas = renderer.domElement;
  canvas.setAttribute("aria-hidden", "true");
  canvas.setAttribute("role", "presentation");
  host.appendChild(canvas);

  const glow = makeGlowTexture(own);
  const scene = new Scene();
  scene.background = makeBackdropTexture(own);
  scene.fog = new Fog(0x1b1a2f, 15, 34);

  const camera = new PerspectiveCamera(38, 1, 0.1, 120);

  // Everything that should sway with the pointer lives in `world`.
  const world = new Group();
  scene.add(world);

  /* --- lights --------------------------------------------------------- */
  scene.add(new AmbientLight(0x6a5fb0, 0.35));
  scene.add(new HemisphereLight(0xa99cff, 0x2a1630, 0.85));
  const keyLight = new DirectionalLight(0xc4b8ff, 1.0);
  keyLight.position.set(-5, 7, 6);
  scene.add(keyLight);
  const fire = new PointLight(0xff8a45, 22, 15, 2);
  fire.position.set(0, FLOOR_Y + 1.35, 1.1);
  world.add(fire);
  const focus = new PointLight(0xcfc4ff, 0, 10, 2);
  world.add(focus);

  /* --- furniture ------------------------------------------------------ */
  const platform = buildPlatform(own, glow);
  world.add(platform.group);

  const hearth = buildHearth(own);
  world.add(hearth.group);

  const halo = glowSprite(own, glow, 0xff7a3a, 0.5);
  halo.scale.setScalar(10);
  halo.position.set(0, 0.2, -1.2);
  world.add(halo);

  const aura = glowSprite(own, glow, 0x6953d8, 0.35);
  aura.scale.setScalar(26);
  aura.position.set(-5, 3, -9);
  scene.add(aura);

  const you = buildPerson(own, glow, PALETTE.violet);
  const youSpot = polar(FIGURE_ANGLES.you, STAND_RADIUS);
  you.group.position.set(youSpot[0], FLOOR_Y, youSpot[1]);
  you.group.scale.setScalar(0.95);
  world.add(you.group);

  const familyColours = [PALETTE.orangeSoft, PALETTE.mint, PALETTE.blue];
  const family = FIGURE_ANGLES.family.map((angle, index) => {
    const person = buildPerson(own, glow, familyColours[index]);
    const [x, z] = polar(angle, STAND_RADIUS + 0.1);
    person.group.position.set(x, FLOOR_Y, z);
    person.group.scale.setScalar(index === 1 ? 0.8 : 0.9);
    person.group.rotation.y = MathUtils.degToRad(90 - angle);
    world.add(person.group);
    return person;
  });
  you.group.rotation.y = MathUtils.degToRad(90 - FIGURE_ANGLES.you);

  const padlock = buildPadlock(own, glow);
  const lockSpot = polar(FIGURE_ANGLES.lock, STAND_RADIUS);
  padlock.group.position.set(lockSpot[0], FLOOR_Y, lockSpot[1]);
  padlock.group.rotation.y = MathUtils.degToRad(-18);
  world.add(padlock.group);

  const pills = buildPills(own);
  world.add(pills.group);

  const embers = buildEmbers(own, glow);
  world.add(embers.points);

  scene.add(buildStars(own, glow));

  const mouth = hearth.mouth;
  const chimney = hearth.chimney;

  /* --- animated state ------------------------------------------------- */
  let stage: SceneStage = options.stage;
  const mood: StageMood = { ...STAGE_MOODS[stage] };
  const rig = {
    position: new Vector3(...STAGE_RIGS[stage].position),
    target: new Vector3(...STAGE_RIGS[stage].target),
  };
  let intro = 0; // the hearth lights up as the scene fades in
  let pulse = 0;
  let distanceScale = 1;
  const pointer = { x: 0, y: 0, tx: 0, ty: 0 };

  const scratchPosition = new Vector3();
  const scratchTarget = new Vector3();
  const focusPosition = new Vector3();
  let focusIntensity = 0;

  function update(dt: number, time: number, snap: boolean) {
    const k = snap ? Infinity : dt;

    // Mood: damped toward the stage's target values.
    const goal = STAGE_MOODS[stage];
    (Object.keys(goal) as Array<keyof StageMood>).forEach((key) => {
      mood[key] = damp(mood[key], goal[key], 2.2, k);
    });
    intro = damp(intro, 1, 1.1, k);
    pulse = snap ? 0 : damp(pulse, 0, 2.6, dt);

    // Pointer parallax.
    pointer.x = damp(pointer.x, pointer.tx, 3.2, k);
    pointer.y = damp(pointer.y, pointer.ty, 3.2, k);

    // Camera glides to the station. Narrow screens back away to keep the hearth in frame.
    const rigTarget = STAGE_RIGS[stage];
    scratchTarget.set(...rigTarget.target);
    scratchPosition.set(...rigTarget.position).sub(scratchTarget).multiplyScalar(distanceScale).add(scratchTarget);
    rig.position.set(
      damp(rig.position.x, scratchPosition.x, 1.9, k),
      damp(rig.position.y, scratchPosition.y, 1.9, k),
      damp(rig.position.z, scratchPosition.z, 1.9, k),
    );
    rig.target.set(
      damp(rig.target.x, scratchTarget.x, 2.4, k),
      damp(rig.target.y, scratchTarget.y, 2.4, k),
      damp(rig.target.z, scratchTarget.z, 2.4, k),
    );
    camera.position.set(
      rig.position.x + pointer.x * 0.7 + Math.sin(time * 0.17) * 0.25,
      rig.position.y + pointer.y * 0.4 + Math.sin(time * 0.23) * 0.08,
      rig.position.z,
    );
    camera.lookAt(rig.target);
    world.rotation.y = pointer.x * 0.12 + Math.sin(time * 0.12) * 0.04;
    world.rotation.x = -pointer.y * 0.03;

    // Hearth.
    const intensity = mood.flame * (0.25 + 0.75 * intro) + pulse * 0.35;
    hearth.update(time, Math.max(0.05, intensity));
    const flicker = 1 + 0.07 * Math.sin(time * 11) + 0.04 * Math.sin(time * 17.3 + 1);
    fire.intensity = 22 * intensity * flicker;
    halo.material.opacity = 0.18 + 0.32 * Math.min(1.3, intensity);
    platform.pool.opacity = 0.12 + 0.2 * Math.min(1.3, intensity);
    embers.update(time, snap ? 0 : dt, intensity, mouth, chimney);

    // Figures.
    const bob = (offset: number) => Math.sin(time * 1.4 + offset) * 0.025;
    const lightFigure = (figure: typeof you, glowAmount: number, offset: number, baseY: number) => {
      figure.body.emissiveIntensity = 0.08 + glowAmount * 0.7;
      figure.ring.opacity = glowAmount * 0.85;
      figure.group.position.y = baseY + Math.max(0, bob(offset)) * (0.4 + glowAmount);
    };
    lightFigure(you, mood.youGlow, 0, FLOOR_Y);
    family.forEach((figure, index) => lightFigure(figure, mood.familyGlow, 1.3 + index * 1.1, FLOOR_Y));

    // Padlock; typing makes it rattle while it is the subject.
    const rattle = stage === "signin" ? pulse : 0;
    padlock.update(mood.lockOpen, mood.lockGlow, rattle, time);
    padlock.group.position.y = FLOOR_Y + Math.sin(time * 1.1) * 0.02;

    // Spotlight on the step's subject.
    const spot = FOCUS[stage];
    if (spot) {
      scratchTarget.set(...spot.offset).add(rig.target);
      focusPosition.set(
        damp(focusPosition.x, scratchTarget.x, 2, k),
        damp(focusPosition.y, scratchTarget.y, 2, k),
        damp(focusPosition.z, scratchTarget.z, 2, k),
      );
      focus.color.setHex(spot.color);
    }
    focusIntensity = damp(focusIntensity, spot ? spot.intensity : 0, 2.4, k);
    focus.intensity = focusIntensity;
    focus.position.copy(focusPosition);

    // Capsules and tablets.
    pills.update(time, snap ? 0 : dt, mood.ringMix, mood.pillSpeed, camera.position);
  }

  /** Put the camera straight on its station, e.g. before the first frame. */
  function snapCamera() {
    const station = STAGE_RIGS[stage];
    rig.target.set(...station.target);
    rig.position.set(...station.position).sub(rig.target).multiplyScalar(distanceScale).add(rig.target);
  }

  /* --- sizing --------------------------------------------------------- */
  let pixelRatioCeiling = Infinity;

  function layout() {
    const width = host.clientWidth;
    const height = host.clientHeight;
    if (width === 0 || height === 0) return;
    renderer.setPixelRatio(Math.min(pixelRatioFor(view.devicePixelRatio, width), pixelRatioCeiling));
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    distanceScale = distanceScaleForAspect(camera.aspect);

    const card = host.closest(".welcome")?.querySelector(".welcome-panel");
    const shift = sceneShiftPx(width, card ? card.getBoundingClientRect().right : null);
    const lift = sceneLiftPx(width, height);
    if (shift > 0 || lift > 0) camera.setViewOffset(width, height, -shift, lift, width, height);
    else camera.clearViewOffset();
    camera.updateProjectionMatrix();
  }

  /* --- loop ----------------------------------------------------------- */
  const reducedQuery = view.matchMedia("(prefers-reduced-motion: reduce)");
  const coarse = view.matchMedia("(pointer: coarse)").matches;
  const minFrameMs = coarse ? 1000 / 30 : 1000 / 60 - 1;

  let reduced = reducedQuery.matches;
  let frozen = false; // governor gave up animating
  let hidden = host.ownerDocument.hidden;
  let contextLost = false;
  let disposed = false;
  let ready = false;
  let frameHandle = 0;
  let stillHandle = 0;
  let looping = false;
  let lastFrame = 0;
  let time = 0;

  // Frame-rate governor: if the machine cannot sustain the scene, first render
  // fewer pixels, then give up animating and keep a still picture.
  let governorFrames = 0;
  let governorStart = 0; // 0 = not started; restarts after every resume
  let governorGraceEnd = 0; // ignore shader-compile hitches right after starting
  let governorLevel = 0;

  const animating = () => !reduced && !frozen && !hidden && !contextLost && !disposed;

  function fail(error: unknown) {
    if (disposed) return;
    stopLoop();
    options.onFail(error);
  }

  function draw() {
    renderer.render(scene, camera);
  }

  function frame(now: number) {
    frameHandle = view.requestAnimationFrame(frame);
    const elapsed = now - lastFrame;
    if (elapsed < minFrameMs) return;
    lastFrame = now;
    const dt = Math.min(elapsed / 1000, 0.1);
    time += dt;
    try {
      update(dt, time, false);
      draw();
    } catch (error) {
      fail(error);
      return;
    }
    govern(now);
  }

  function govern(now: number) {
    if (governorStart === 0) {
      governorStart = now;
      governorGraceEnd = now + 1200;
      return;
    }
    if (now < governorGraceEnd) {
      governorStart = now;
      governorFrames = 0;
      return;
    }
    governorFrames += 1;
    const span = now - governorStart;
    if (span < 1500) return;
    const fps = (governorFrames * 1000) / span;
    governorStart = now;
    governorFrames = 0;
    if (fps >= 24) return;
    governorLevel += fps < 8 ? 2 : 1; // hopelessly slow: skip a step
    if (governorLevel === 1) {
      pixelRatioCeiling = 1;
      layout();
    } else if (governorLevel === 2) {
      pixelRatioCeiling = 0.75;
      layout();
    } else {
      // Too slow to animate: keep a still picture and stop spending cycles.
      frozen = true;
      stopLoop();
      scheduleStill();
    }
  }

  function startLoop() {
    if (looping || !ready || !animating()) return;
    looping = true;
    lastFrame = view.performance.now();
    governorStart = 0;
    frameHandle = view.requestAnimationFrame(frame);
  }

  function stopLoop() {
    if (!looping) return;
    looping = false;
    view.cancelAnimationFrame(frameHandle);
  }

  /** One settled frame, used whenever nothing is animating. */
  function scheduleStill() {
    if (stillHandle || disposed || !ready) return;
    stillHandle = view.requestAnimationFrame(() => {
      stillHandle = 0;
      if (disposed || contextLost || looping) return;
      try {
        update(0, reduced ? STILL_TIME : time, true);
        draw();
      } catch (error) {
        fail(error);
      }
    });
  }

  /* --- events --------------------------------------------------------- */
  const resizeObserver = new ResizeObserver(() => {
    layout();
    if (!looping) scheduleStill();
  });
  resizeObserver.observe(host);
  const card = host.closest(".welcome")?.querySelector(".welcome-panel");
  if (card) resizeObserver.observe(card);

  const onPointerMove = (event: PointerEvent) => {
    pointer.tx = MathUtils.clamp((event.clientX / Math.max(1, view.innerWidth)) * 2 - 1, -1, 1);
    pointer.ty = MathUtils.clamp(-((event.clientY / Math.max(1, view.innerHeight)) * 2 - 1), -1, 1);
  };
  view.addEventListener("pointermove", onPointerMove, { passive: true });
  // Ease back to centre when the pointer leaves the page.
  const onPointerLeave = () => {
    pointer.tx = 0;
    pointer.ty = 0;
  };
  host.ownerDocument.documentElement.addEventListener("pointerleave", onPointerLeave);

  const onVisibility = () => {
    hidden = host.ownerDocument.hidden;
    if (hidden) stopLoop();
    else startLoop();
  };
  host.ownerDocument.addEventListener("visibilitychange", onVisibility);

  const onMotionPreference = () => {
    reduced = reducedQuery.matches;
    if (reduced) {
      stopLoop();
      pointer.tx = pointer.ty = 0;
      scheduleStill();
    } else {
      startLoop();
    }
  };
  reducedQuery.addEventListener("change", onMotionPreference);

  let restoreTimer = 0;
  const onContextLost = (event: Event) => {
    event.preventDefault(); // allow the browser to restore it
    contextLost = true;
    stopLoop();
    restoreTimer = view.setTimeout(() => fail(new Error("WebGL context was lost")), 4000);
  };
  const onContextRestored = () => {
    contextLost = false;
    view.clearTimeout(restoreTimer);
    if (animating()) startLoop();
    else scheduleStill();
  };
  canvas.addEventListener("webglcontextlost", onContextLost);
  canvas.addEventListener("webglcontextrestored", onContextRestored);

  const offPulse = onScenePulse(() => {
    if (reduced || !animating()) return;
    pulse = Math.min(1.4, pulse + 0.7);
    embers.burst();
  });

  /* --- go ------------------------------------------------------------- */
  layout();
  snapCamera(); // start on the station for this screen size instead of gliding in from the default

  // Compile shaders off the critical path where the browser supports it, so
  // the first frame does not stall the form the person is already filling in.
  // three.js polls the programs from timers while this runs, so the GPU
  // resources must not be released until it has settled.
  let compileSettled = false;
  let releaseWhenSettled = false;

  function releaseGpu() {
    own.dispose();
    scene.clear();
    renderer.dispose();
    renderer.forceContextLoss();
  }

  void renderer
    .compileAsync(scene, camera)
    .catch(() => undefined)
    .then(() => {
      compileSettled = true;
      if (disposed) {
        if (releaseWhenSettled) releaseGpu();
        return;
      }
      try {
        update(0, reduced ? STILL_TIME : 0, reduced);
        draw();
      } catch (error) {
        fail(error);
        return;
      }
      ready = true;
      options.onReady();
      if (animating()) startLoop();
    });

  return {
    setStage(next) {
      if (next === stage) return;
      stage = next;
      if (reduced || frozen) scheduleStill();
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      stopLoop();
      if (stillHandle) view.cancelAnimationFrame(stillHandle);
      view.clearTimeout(restoreTimer);
      resizeObserver.disconnect();
      view.removeEventListener("pointermove", onPointerMove);
      host.ownerDocument.documentElement.removeEventListener("pointerleave", onPointerLeave);
      host.ownerDocument.removeEventListener("visibilitychange", onVisibility);
      reducedQuery.removeEventListener("change", onMotionPreference);
      canvas.removeEventListener("webglcontextlost", onContextLost);
      canvas.removeEventListener("webglcontextrestored", onContextRestored);
      offPulse();
      canvas.remove();
      if (compileSettled) releaseGpu();
      else releaseWhenSettled = true;
    },
  };
}
