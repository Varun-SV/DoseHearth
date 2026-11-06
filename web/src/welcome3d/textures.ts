/**
 * Procedural textures, drawn on small 2D canvases so the scene needs no image
 * files (the production Content-Security-Policy only allows same-origin
 * assets, and a login screen should not wait on downloads).
 */

import { CanvasTexture, SRGBColorSpace } from "three";
import type { Own } from "./own";

function paintTexture(
  own: Own,
  width: number,
  height: number,
  paint: (ctx: CanvasRenderingContext2D) => void,
): CanvasTexture {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (ctx) paint(ctx);
  const texture = own.add(new CanvasTexture(canvas));
  texture.colorSpace = SRGBColorSpace;
  return texture;
}

/** White soft radial falloff. Tinted by the material, used for halos, embers and stars. */
export function makeGlowTexture(own: Own): CanvasTexture {
  return paintTexture(own, 128, 128, (ctx) => {
    const gradient = ctx.createRadialGradient(64, 64, 0, 64, 64, 64);
    gradient.addColorStop(0, "rgba(255,255,255,1)");
    gradient.addColorStop(0.22, "rgba(255,255,255,0.6)");
    gradient.addColorStop(0.55, "rgba(255,255,255,0.14)");
    gradient.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, 128, 128);
  });
}

/** Night-sky backdrop. Kept in step with the CSS gradient shown while loading. */
export function makeBackdropTexture(own: Own): CanvasTexture {
  return paintTexture(own, 4, 256, (ctx) => {
    const gradient = ctx.createLinearGradient(0, 0, 0, 256);
    gradient.addColorStop(0, "#12141b");
    gradient.addColorStop(0.58, "#1b1a2f");
    gradient.addColorStop(1, "#2a1c2c");
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, 4, 256);
  });
}
