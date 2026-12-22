/**
 * faceSupport.ts - stand-in for the old app's faceSupport.ts (which also holds React hooks), so faceRig.ts can be copied
 * unchanged. Only the slow-phone constants faceRig.ts imports (values copied unchanged) and the checks entry.ts uses.
 */

export const SLOW_FPS = 20;
export const SLOW_SECONDS = 3;
export const SETTLE_MS = 2500;

export function webglAvailable(): boolean {
  try {
    const canvas = document.createElement("canvas");
    if (canvas.getContext("webgl2") !== null) {
      return true;
    }
    return canvas.getContext("webgl") !== null;
  } catch {
    return false;
  }
}

export function savingData(): boolean {
  const connection = (navigator as unknown as { connection?: { saveData?: boolean } }).connection;
  return connection !== undefined && connection.saveData === true;
}

export function reducedMotion(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}
