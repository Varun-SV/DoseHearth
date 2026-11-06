import { describe, expect, it } from "vitest";
import {
  SIDE_BY_SIDE_MIN_WIDTH,
  STAGE_MOODS,
  STAGE_RIGS,
  damp,
  distanceScaleForAspect,
  pixelRatioFor,
  sceneLiftPx,
  sceneShiftPx,
} from "./rig";

const STAGES = ["household", "you", "signin", "review", "login"] as const;

describe("stage tables", () => {
  it("define a camera station and a mood for every stage", () => {
    for (const stage of STAGES) {
      expect(STAGE_RIGS[stage].position).toHaveLength(3);
      expect(STAGE_RIGS[stage].target).toHaveLength(3);
      expect(STAGE_MOODS[stage]).toBeDefined();
    }
    expect(Object.keys(STAGE_RIGS).sort()).toEqual([...STAGES].sort());
    expect(Object.keys(STAGE_MOODS).sort()).toEqual([...STAGES].sort());
  });

  it("keeps every camera clear of the capsule band so none fills the lens", () => {
    for (const stage of STAGES) {
      const [x, , z] = STAGE_RIGS[stage].position;
      expect(Math.hypot(x, z)).toBeGreaterThan(7);
    }
  });

  it("gives each stage its own subject", () => {
    expect(STAGE_MOODS.you.youGlow).toBe(1);
    expect(STAGE_MOODS.signin.lockOpen).toBe(1);
    expect(STAGE_MOODS.review.ringMix).toBe(1);
    expect(STAGE_MOODS.household.ringMix).toBe(0);
  });
});

describe("damp", () => {
  it("does not move when dt is zero", () => {
    expect(damp(3, 10, 4, 0)).toBe(3);
  });

  it("closes the gap without overshooting", () => {
    let value = 0;
    let previous = -1;
    for (let i = 0; i < 120; i += 1) {
      value = damp(value, 10, 3, 1 / 60);
      expect(value).toBeGreaterThanOrEqual(previous);
      expect(value).toBeLessThanOrEqual(10);
      previous = value;
    }
    expect(value).toBeGreaterThan(9.5);
  });

  it("is independent of the frame rate", () => {
    let fast = 0;
    for (let i = 0; i < 120; i += 1) fast = damp(fast, 10, 2, 1 / 120);
    let slow = 0;
    for (let i = 0; i < 30; i += 1) slow = damp(slow, 10, 2, 1 / 30);
    expect(fast).toBeCloseTo(slow, 6);
  });

  it("snaps straight to the target for an infinite step (reduced motion)", () => {
    expect(damp(-4, 7, 2, Infinity)).toBe(7);
  });
});

describe("distanceScaleForAspect", () => {
  it("leaves wide screens alone and backs away on portrait ones", () => {
    expect(distanceScaleForAspect(1.6)).toBe(1);
    expect(distanceScaleForAspect(1.15)).toBe(1);
    expect(distanceScaleForAspect(390 / 844)).toBeGreaterThan(1.5);
    expect(distanceScaleForAspect(360 / 740)).toBeGreaterThan(distanceScaleForAspect(390 / 844));
  });

  it("is clamped and tolerates nonsense", () => {
    expect(distanceScaleForAspect(0.01)).toBe(2.2);
    expect(distanceScaleForAspect(0)).toBe(1);
    expect(distanceScaleForAspect(Number.NaN)).toBe(1);
  });
});

describe("layout helpers", () => {
  it("shifts the scene beside the card only on wide screens", () => {
    expect(sceneShiftPx(SIDE_BY_SIDE_MIN_WIDTH - 1, 500)).toBe(0);
    expect(sceneShiftPx(1280, null)).toBe(0);
    // Card ends at 560 of 1280: the free area centres at 920, 280px right of the middle.
    expect(sceneShiftPx(1280, 560)).toBe(280);
    expect(sceneShiftPx(1280, 5000)).toBe(384); // clamped to 30% of the width
    expect(sceneShiftPx(1280, 0)).toBe(0);
  });

  it("lifts the scene above the bottom card only on narrow screens", () => {
    expect(sceneLiftPx(1280, 800)).toBe(0);
    expect(sceneLiftPx(390, 844)).toBeGreaterThan(100);
  });

  it("caps the device pixel ratio at 2, and lower on phones", () => {
    expect(pixelRatioFor(3, 1280)).toBe(2);
    expect(pixelRatioFor(1, 1280)).toBe(1);
    expect(pixelRatioFor(3, 390)).toBe(1.5);
    expect(pixelRatioFor(0, 1280)).toBe(1);
    expect(pixelRatioFor(Number.NaN, 1280)).toBe(1);
  });
});
