/**
 * frameMeter.ts - how fast a phone draws, second by second, for the companion's slow-phone switch (design 7.05.04 C6 A;
 * FM1 A, founder 2026-11-07: "also approve").
 *
 * WHAT
 *   frameMeter(fps, seconds, settleMs, startMs) -> FrameMeter
 *     meter.frame(nowMs) -> "slow" | "fast" | null   called once per drawn frame: "slow" after `seconds` whole seconds in a
 *                                                    row under `fps` frames, "fast" after `seconds` in a row at `fps` or
 *                                                    more, else null. Frames in the first settleMs after startMs never
 *                                                    count (the figure is still growing in and loading its pictures).
 *
 * WHY
 *   One 3-second stall while the figure grew in turned it still for the rest of the page (found 2026-11-07 in a real
 *   browser). The same rule now decides "too slow" (faceRig.ts) and "recovered" (faceSupport.ts).
 *
 * HOW
 *   Pure: it reads only the times it is given, so its unit tests need no browser (frontend/tests/companions/).
 *   A second's count starts at its first counted frame; after a "slow" or "fast" answer the run starts again.
 */

export type FrameVerdict = "slow" | "fast" | null;

export interface FrameMeter {
  frame(nowMs: number): FrameVerdict;
}

export function frameMeter(fps: number, seconds: number, settleMs: number, startMs: number): FrameMeter {
  const countFrom = startMs + settleMs;
  let secondStarted = -1;     // -1: no counted frame yet
  let framesThisSecond = 0;
  let slowRun = 0;            // whole seconds in a row under fps
  let fastRun = 0;            // whole seconds in a row at fps or more

  function frame(nowMs: number): FrameVerdict {
    // 1. Still settling: nothing counts.
    if (nowMs < countFrom) {
      return null;
    }
    // 2. The first counted frame opens the first second.
    if (secondStarted < 0) {
      secondStarted = nowMs;
      framesThisSecond = 1;
      return null;
    }
    // 3. A frame inside the second.
    if (nowMs - secondStarted < 1000) {
      framesThisSecond = framesThisSecond + 1;
      return null;
    }
    // 4. A second is over: was it slow or fast? This frame opens the next one.
    if (framesThisSecond < fps) {
      slowRun = slowRun + 1;
      fastRun = 0;
    } else {
      fastRun = fastRun + 1;
      slowRun = 0;
    }
    secondStarted = nowMs;
    framesThisSecond = 1;
    if (slowRun >= seconds) {
      slowRun = 0;
      return "slow";
    }
    if (fastRun >= seconds) {
      fastRun = 0;
      return "fast";
    }
    return null;
  }

  return { frame };
}
