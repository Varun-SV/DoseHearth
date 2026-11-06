/**
 * Camera stations and scene "moods" for each stage of the welcome flow.
 *
 * This file deliberately imports nothing from three.js: it is plain data and
 * arithmetic so it can be unit tested in node and shared by the scene code.
 *
 * World layout (units are arbitrary): the hearth house sits at the origin on a
 * round platform, the "you" figure stands front-left, the lock pedestal
 * front-right, and three more family figures stand around the back.
 */

import type { SceneStage } from "../welcomeSteps";

export type Vec3 = readonly [number, number, number];

export interface StageRig {
  /** Camera position. */
  position: Vec3;
  /** Point the camera looks at. */
  target: Vec3;
}

export const STAGE_RIGS: Record<SceneStage, StageRig> = {
  // Wide and frontal: the whole hearth and its platform.
  household: { position: [0, 0.9, 10.2], target: [0, 0, 0] },
  // Glide left and in: the first person steps into the light.
  you: { position: [-2.3, 0.5, 7.6], target: [-0.9, -0.3, 1.0] },
  // Glide right: the lock that will guard the account.
  signin: { position: [2.3, 0.5, 7.6], target: [0.9, -0.2, 1.0] },
  // Pull back and rise: everyone gathered, medicines circling the hearth.
  review: { position: [0, 2.5, 11.6], target: [0, -0.2, 0] },
  // Calm frontal view for the sign-in form.
  login: { position: [0.4, 0.7, 9.6], target: [0, -0.1, 0] },
};

export interface StageMood {
  /** 0..1 glow of the figure that represents the person setting up. */
  youGlow: number;
  /** 0..1 glow of the other household figures. */
  familyGlow: number;
  /** 0 = padlock closed, 1 = wide open. */
  lockOpen: number;
  /** 0..1 glow of the padlock. */
  lockGlow: number;
  /** Fire strength; 1 is a calm hearth. */
  flame: number;
  /** 0 = capsules drift widely, 1 = they ring the hearth. */
  ringMix: number;
  /** Multiplier on how fast the capsules circle. */
  pillSpeed: number;
}

export const STAGE_MOODS: Record<SceneStage, StageMood> = {
  household: { youGlow: 0.2, familyGlow: 0.08, lockOpen: 0, lockGlow: 0.15, flame: 1, ringMix: 0, pillSpeed: 1 },
  you: { youGlow: 1, familyGlow: 0.08, lockOpen: 0, lockGlow: 0.1, flame: 0.95, ringMix: 0, pillSpeed: 0.8 },
  signin: { youGlow: 0.35, familyGlow: 0.06, lockOpen: 1, lockGlow: 1, flame: 0.9, ringMix: 0, pillSpeed: 0.8 },
  review: { youGlow: 0.85, familyGlow: 0.8, lockOpen: 0, lockGlow: 0.7, flame: 1.3, ringMix: 1, pillSpeed: 1.5 },
  login: { youGlow: 0.3, familyGlow: 0.3, lockOpen: 0, lockGlow: 0.3, flame: 1.1, ringMix: 0, pillSpeed: 0.9 },
};

/**
 * Frame-rate independent exponential smoothing: moves `current` toward
 * `target`, closing a fraction `1 - exp(-lambda * dt)` of the gap per step.
 */
export function damp(current: number, target: number, lambda: number, dt: number): number {
  return target + (current - target) * Math.exp(-lambda * dt);
}

/**
 * Narrow (portrait) screens see far less horizontally for the same distance,
 * so the camera backs away until the hearth still fits. Wide screens keep 1.
 */
export function distanceScaleForAspect(aspect: number): number {
  if (!Number.isFinite(aspect) || aspect <= 0) return 1;
  const scale = Math.pow(1.15 / aspect, 0.65);
  return Math.min(2.2, Math.max(1, scale));
}

/** Viewports at least this wide put the card beside the scene instead of over it. */
export const SIDE_BY_SIDE_MIN_WIDTH = 900;

/**
 * Pixels to shift the rendered scene to the right so its centre sits in the
 * free space beside the card rather than behind it. Zero on narrow screens.
 */
export function sceneShiftPx(viewportWidth: number, cardRight: number | null): number {
  if (viewportWidth < SIDE_BY_SIDE_MIN_WIDTH || cardRight === null) return 0;
  const freeCentre = (cardRight + viewportWidth) / 2;
  const shift = freeCentre - viewportWidth / 2;
  return Math.min(Math.max(shift, 0), viewportWidth * 0.3);
}

/**
 * On narrow screens the card sits at the bottom, so the scene is lifted into
 * the space above it. Returns how many pixels to move the picture up.
 */
export function sceneLiftPx(viewportWidth: number, viewportHeight: number): number {
  if (viewportWidth >= SIDE_BY_SIDE_MIN_WIDTH) return 0;
  return Math.round(viewportHeight * 0.22);
}

/** Device pixel ratio actually used: capped at 2, lower on phones to save battery. */
export function pixelRatioFor(devicePixelRatio: number, viewportWidth: number): number {
  const cap = viewportWidth < 640 ? 1.5 : 2;
  const ratio = Number.isFinite(devicePixelRatio) && devicePixelRatio > 0 ? devicePixelRatio : 1;
  return Math.min(ratio, cap);
}
