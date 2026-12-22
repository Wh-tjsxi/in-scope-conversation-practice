/**
 * faceRig.ts - the companion's moving face: the approved PixiJS rig (design 7.05.04, approved by the founder 2026-11-05;
 * the prototype is scratchpad face_rig/rig_template.html, approved as "the rigs" the same day).
 *
 * WHAT
 *   makeFaceRig(pack, onSlow) -> FaceRig   the face drawn from its pack (layers, depths, lip colours)
 *   FaceRig.say(words, secondsIn)          the line to mouth: its timed words, and its clock (null when nothing plays)
 *   FaceRig.setCalm(calm)                  reduced motion: sway, breathing and nods off; blinks and the mouth stay
 *   FaceRig.run(on)                        the drawing loop on or off (off screen, page hidden, still picture)
 *   FaceRig.destroy()                      frees the canvas and its pictures
 *
 * WHY
 *   The rig is built and approved in PixiJS (proposal §4.1: rewriting it would risk the look); its maths and drawing
 *   are copied unchanged: every layer is a small mesh moved by one warp (near layers move more on a head turn, the
 *   face bends by its own depth map), idle breath, sway and random blinks, and a mouth drawn by code in the
 *   character's own lip colours, turned through the same warp.
 *
 * HOW
 *   Loaded only with a face (CompanionFace imports this file lazily, so pixi.js is its own chunk). At most 30 frames a
 *   second. While a line plays, its mouth poses come from mouthTimeline.ts, timed by the line's own clock (the stream's
 *   AudioContext). A phone that draws fewer than SLOW_FPS frames a second for SLOW_SECONDS calls onSlow once: the face
 *   then shows its still picture (C6 A). FM1 A (2026-11-07): the first SETTLE_MS after each start never count
 *   (frameMeter.ts), and faceSupport.ts's useFaceMode brings the face back when the phone recovers.
 */
import * as PIXI from "pixi.js";
import { packUrl, type FacePack, type PackLayer, type PackSlot } from "./companionApi";
import { SETTLE_MS, SLOW_FPS, SLOW_SECONDS } from "./faceSupport";
import { frameMeter } from "./frameMeter";   // FM1 A (2026-11-07): the slow rule, settling first
import { POSE_KEYS, buildTimeline, keyAt, poseNumbers, type PoseNumbers, type Timeline, type TimedWord } from "./mouthTimeline";

export interface FaceRig {
  view: HTMLCanvasElement;
  say(words: TimedWord[], secondsIn: () => number | null): void;
  setCalm(calm: boolean): void;
  run(on: boolean): void;
  destroy(): void;
}

type Point = [number, number];

interface Part {
  name: string;
  kind: "layer" | "slot";
  group: string;
  z: number;
  shape: number;
  near: number[];
  cols: number;
  rows: number;
  mesh: PIXI.SimplePlane;
  rest: number[];
  hidden: boolean;
}

interface FaceState {
  breath: number;
  headX: number;
  headY: number;
  tilt: number;
  blink: number;
  brows: number;
  mouth: PoseNumbers;
}

const MOUTH_Z = 0.16;          // the mouth's depth, the same as the mouth layer
const ATTACK_S = 0.05;         // a pose number rising eases in over ~50 ms
const RELEASE_S = 0.1;         // falling (closing) eases over ~100 ms
const CLOSE_S = 0.03;          // m/b/p: the lips must really meet, so they close faster
const MOUTH_STEPS = 16;        // points along each edge of the mouth, corner to corner
const MAX_FPS = 30;            // proposal §4.1: half the battery of 60 for a face that moves slowly

// Small maths helpers.
function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}

// 0 below a, 1 above b, smooth between: crossfades.
function smoothstep(a: number, b: number, v: number): number {
  const t = clamp((v - a) / (b - a), 0, 1);
  return t * t * (3 - 2 * t);
}

// A quick rise and slow fall that peaks at 1 when since = tau: one nod or one brow lift.
function pulse(since: number, tau: number): number {
  if (since <= 0) {
    return 0;
  }
  const k = since / tau;
  return k * Math.exp(1 - k);
}

// A blink's lid curve over 0.16 s: close fast, hold, open a bit slower.
function blinkCurve(since: number): number {
  if (since < 0 || since > 0.16) {
    return 0;
  }
  if (since < 0.06) {
    return since / 0.06;
  }
  if (since < 0.08) {
    return 1;
  }
  return 1 - (since - 0.08) / 0.08;
}

function hex(rgb: number[]): number {
  return (rgb[0] << 16) + (rgb[1] << 8) + rgb[2];
}

// A colour made darker (k < 1), for the tongue's and the teeth's shaded edges.
function darker(rgb: number[], k: number): number[] {
  return [Math.round(rgb[0] * k), Math.round(rgb[1] * k), Math.round(rgb[2] * k)];
}

async function loadTexture(url: string): Promise<PIXI.Texture> {
  const picture = new Image();
  picture.src = url;
  await picture.decode();
  return PIXI.Texture.from(picture);
}

export async function makeFaceRig(pack: FacePack, onSlow: () => void): Promise<FaceRig> {
  const head = pack.head;
  const lip = pack.lip;
  // Motion sizes, in pack pixels or head units (the head is about head.hw px from centre to cheek).
  const TURN = head.hw * 0.28;        // how far a point one head-unit in front moves on a full turn
  const SHIFT = head.hw * 0.10;       // the whole head shifts this much on a full turn
  const SQUEEZE = 0.05;               // a full turn narrows the face by 5 %
  const ROUND = 0.35;                 // the head's dome: its middle counts as this much nearer than its edge
  const BROW_LIFT = head.hw * 0.07;   // brows at 1 lift this many px

  const app = new PIXI.Application({ width: pack.size[0], height: pack.size[1], backgroundAlpha: 0, antialias: true,
    autoStart: false });
  app.ticker.maxFPS = MAX_FPS;

  const parts: Part[] = [];
  const slots: Record<string, Part> = {};
  const mouthShade = new PIXI.Graphics();   // the soft lower-lip shade (blurred)
  const mouthLips = new PIXI.Graphics();    // painted lips, their shadow and gloss (soft lips only; lightly blurred)
  const mouthLines = new PIXI.Graphics();   // opening, teeth, tongue and lip line
  mouthShade.filters = [new PIXI.BlurFilter(2, 2)];
  mouthLips.filters = [new PIXI.BlurFilter(0.8, 2)];

  let motion = 1;
  let timeline: Timeline = buildTimeline([]);
  let secondsIn: () => number | null = () => null;
  let nextBlink = 2 + Math.random() * 4;
  let blinkStart = -10;
  let doubleBlink = false;
  const mouthNow = poseNumbers("rest");

  // --- the warp: where a rest-pose point goes for a face state ------------------------------------------------------

  function bodyLift(y: number, s: FaceState): number {
    // Breathing lifts the body from the bottom of the picture.
    return (y - pack.size[1]) * 0.008 * s.breath;
  }

  function bodyPoint(x: number, y: number, s: FaceState): Point {
    return [x + s.headX * SHIFT * 0.15, y + bodyLift(y, s)];
  }

  function headPoint(x: number, y: number, z: number, s: FaceState): Point {
    // 1. The head's dome: the middle of the face counts as nearer than its edges.
    const u = clamp((x - head.cx) / head.hw, -1, 1);
    const v = clamp((y - head.cy) / head.hh, -1, 1);
    const dome = ROUND * Math.sqrt(1 - u * u) * Math.sqrt(1 - v * v);
    const depth = z + dome;
    // 2. Turn and nod: near points move more; the face narrows a little.
    let px = head.cx + (x - head.cx) * (1 - SQUEEZE * Math.abs(s.headX)) + s.headX * (TURN * depth + SHIFT);
    let py = head.cy + (y - head.cy) * (1 - SQUEEZE * Math.abs(s.headY)) + s.headY * (TURN * depth + SHIFT);
    // 3. Tilt: rotate about the chin.
    const a = s.tilt * Math.PI / 180;
    const dx = px - pack.neck.x;
    const dy = py - pack.neck.y;
    px = pack.neck.x + dx * Math.cos(a) - dy * Math.sin(a);
    py = pack.neck.y + dx * Math.sin(a) + dy * Math.cos(a);
    // 4. The head rides on the breathing body.
    py = py + bodyLift(pack.neck.y, s);
    return [px, py];
  }

  // --- the parts: one mesh per layer or picture slot --------------------------------------------------------------

  async function makePart(info: PackLayer | PackSlot, name: string, kind: "layer" | "slot", group: string,
                          shape: number, near: number[]): Promise<Part> {
    let file = "";
    if (info.file !== null) {
      file = info.file;
    }
    const texture = await loadTexture(packUrl(pack.id, file));
    const mesh = new PIXI.SimplePlane(texture, info.cols, info.rows);
    mesh.autoResize = false;
    // Each vertex's rest position.
    const rest: number[] = [];
    for (let r = 0; r < info.rows; r++) {
      for (let c = 0; c < info.cols; c++) {
        rest.push(info.x + info.w * c / (info.cols - 1));
        rest.push(info.y + info.h * r / (info.rows - 1));
      }
    }
    return { name, kind, group, z: info.z, shape, near, cols: info.cols, rows: info.rows, mesh, rest, hidden: false };
  }

  // Move every vertex of one part for face state s.
  function placePart(part: Part, s: FaceState): void {
    const buffer = part.mesh.geometry.getBuffer("aVertexPosition");
    // A SimplePlane's vertex buffer is a Float32Array; pixi types it as a plain typed array.
    const out = buffer.data as unknown as Float32Array;
    const eyeY = pack.eyeLine.cy;
    const neckTop = pack.neck.y - head.hh * 0.15;
    const neckSpan = head.hh * 0.6;
    for (let i = 0; i < part.rest.length / 2; i++) {
      const x = part.rest[i * 2];
      let y = part.rest[i * 2 + 1];
      let z = part.z;
      // The layer's own depth map bends the mesh (face, hair).
      if (part.near.length > 0) {
        z = z + part.shape * part.near[i] * 2;
      }
      // Eyes: squash toward the eye line as they close (only when there is no "half" picture).
      if (part.group === "eyes" && slots["eyes_half"] === undefined) {
        y = eyeY + (y - eyeY) * (1 - 0.75 * s.blink);
      }
      // Brows: lift (or lower for a frown).
      if (part.group === "brows") {
        y = y - s.brows * BROW_LIFT;
      }
      let p: Point;
      if (part.group === "body") {
        p = bodyPoint(x, y, s);
      } else if (part.group === "neck") {
        // The neck's top follows the head, its bottom the body.
        const w = clamp(1 - (y - neckTop) / neckSpan, 0, 1);
        const h = headPoint(x, y, z, s);
        const b = bodyPoint(x, y, s);
        p = [h[0] * w + b[0] * (1 - w), h[1] * w + b[1] * (1 - w)];
      } else {
        p = headPoint(x, y, z, s);
      }
      out[i * 2] = p[0];
      out[i * 2 + 1] = p[1];
    }
    buffer.update();
  }

  // --- the face state: idle motion, blinks, talking ---------------------------------------------------------------

  function liveState(t: number): FaceState {
    // 1. Idle: breathing (4 s), a slow sway, a little tilt.
    const s: FaceState = {
      breath: Math.sin(t * Math.PI * 2 / 4) * motion,
      headX: (0.07 * Math.sin(t * 0.37) + 0.04 * Math.sin(t * 0.91)) * motion,
      headY: (0.04 * Math.sin(t * 0.53)) * motion,
      tilt: (1.2 * Math.sin(t * 0.29)) * motion,
      blink: 0,
      brows: 0,
      mouth: poseNumbers("rest"),
    };
    // 2. Blinks every 2 to 6 s, sometimes twice.
    if (t > nextBlink) {
      blinkStart = t;
      doubleBlink = Math.random() < 0.15;
      nextBlink = t + 2 + Math.random() * 4;
    }
    s.blink = blinkCurve(t - blinkStart);
    if (doubleBlink) {
      s.blink = Math.max(s.blink, blinkCurve(t - blinkStart - 0.22));
    }
    // 3. Talking: the mouth from the timeline, nods and brow lifts on stressed words.
    const at = secondsIn();
    if (at !== null) {
      s.mouth = poseNumbers(keyAt(timeline, at).pose);
      for (const start of timeline.nods) {
        s.headY = s.headY + 0.22 * pulse(at - start, 0.14) * motion;
      }
      for (const start of timeline.lifts) {
        s.brows = s.brows + 0.8 * pulse(at - start, 0.18);
      }
      s.brows = clamp(s.brows, -0.5, 1);
    }
    return s;
  }

  function slotAlpha(name: string, half: number, closed: number, browsUp: number): number {
    if (name === "eyes_half") {
      return half;
    }
    if (name === "eyes_closed") {
      return closed;
    }
    if (name === "brows_up") {
      return browsUp;
    }
    return 1;
  }

  function applyState(s: FaceState, dt: number): void {
    // 1. The mouth's numbers ease toward the target pose: rising fast, falling slower, m/b/p closing fastest.
    const pressing = s.mouth.press > 0.5;
    for (const key of POSE_KEYS) {
      const target = s.mouth[key];
      let tau = ATTACK_S;
      if (target < mouthNow[key]) {
        tau = RELEASE_S;
      }
      if (pressing && (key === "open" || key === "press")) {
        tau = CLOSE_S;
      }
      mouthNow[key] = mouthNow[key] + (target - mouthNow[key]) * (1 - Math.exp(-dt / tau));
    }
    drawMouth(mouthNow, s);
    // 2. Eye fades: with a "half" picture, open -> half -> closed; without, the eyes squash and "closed" fades in.
    let open = 1 - smoothstep(0.45, 0.8, s.blink);
    let half = 0;
    let closed = smoothstep(0.45, 0.8, s.blink);
    if (slots["eyes_half"] !== undefined) {
      open = 1 - smoothstep(0.2, 0.4, s.blink);
      half = smoothstep(0.2, 0.4, s.blink) * (1 - smoothstep(0.6, 0.8, s.blink));
      closed = smoothstep(0.6, 0.8, s.blink);
    }
    // 3. Brows: a "brows up" picture fades in as the brows rise, if there is one.
    let browsUp = 0;
    if (slots["brows_up"] !== undefined) {
      browsUp = clamp(s.brows, 0, 1);
    }
    // 4. Each part's opacity, then its vertices.
    for (const part of parts) {
      let alpha = 1;
      if (part.group === "eyes") {
        alpha = open;
      }
      if (part.group === "brows") {
        alpha = 1 - browsUp;
      }
      if (part.kind === "slot") {
        alpha = slotAlpha(part.name, half, closed, browsUp);
      }
      part.mesh.alpha = alpha;
      part.mesh.visible = alpha > 0.001 && !part.hidden;
      if (part.mesh.visible) {
        placePart(part, s);
      }
    }
  }

  // --- the drawn mouth: placed around the lip line in rest pose, then sent through the head warp ----------------------

  // The lip line's own bend at t (-1 left corner .. 1 right corner), from its sampled offsets.
  function bendAt(t: number): number {
    const at = (t + 1) / 2 * (lip.curve.length - 1);
    const i = Math.floor(clamp(at, 0, lip.curve.length - 2));
    const k = at - i;
    return lip.curve[i] * (1 - k) + lip.curve[i + 1] * k;
  }

  // A filled shape from rest-pose points, warped with the head.
  function fillWarped(g: PIXI.Graphics, points: Point[], colour: number, alpha: number, s: FaceState): void {
    const flat: number[] = [];
    for (const p of points) {
      const q = headPoint(p[0], p[1], MOUTH_Z, s);
      flat.push(q[0], q[1]);
    }
    g.beginFill(colour, alpha);
    g.drawPolygon(flat);
    g.endFill();
  }

  // The shape between a top row and a bottom row of points, both corner to corner.
  function fillBand(top: Point[], bottom: Point[], colour: number, alpha: number, s: FaceState): void {
    const shape: Point[] = [];
    for (const p of top) {
      shape.push(p);
    }
    for (let i = bottom.length - 1; i >= 0; i--) {
      shape.push(bottom[i]);
    }
    fillWarped(mouthLines, shape, colour, alpha, s);
  }

  // A thin line along a row of points, dy px thick toward the band; skips the faded corners.
  function fillEdgeLine(row: Point[], dy: number, colour: number, alpha: number, s: FaceState): void {
    const a: Point[] = [];
    const b: Point[] = [];
    for (let i = 2; i < row.length - 2; i++) {
      a.push(row[i]);
      b.push([row[i][0], row[i][1] + dy]);
    }
    fillBand(a, b, colour, alpha, s);
  }

  function drawMouth(m: PoseNumbers, s: FaceState): void {
    mouthShade.clear();
    mouthLips.clear();
    mouthLines.clear();
    const half = lip.halfW * m.w;
    // The opening in pixels: never more than the half-open picture's, smaller when the lips press.
    const openPx = lip.maxOpen * m.open * (1 - m.press);
    // 1. The two edges of the opening, corner to corner. Round lips make the opening fuller.
    const upper: Point[] = [];
    const lower: Point[] = [];
    const ts: number[] = [];
    for (let i = 0; i <= MOUTH_STEPS; i++) {
      const t = -1 + 2 * i / MOUTH_STEPS;
      const bump = Math.pow(Math.max(0, 1 - t * t), 1 - 0.5 * m.round);
      const x = lip.cx + t * half;
      const y = lip.cy + bendAt(t);
      ts.push(t);
      upper.push([x, y - openPx * (0.22 + 0.3 * m.round) * bump - m.press * 0.5 * bump]);
      lower.push([x, y + openPx * 0.78 * bump]);
    }
    // 2. The lower-lip shade (or the painted lips): under the opening, dropping with it; up when the lip tucks.
    if (lip.soft !== undefined) {
      drawSoftLips(m, upper, lower, ts, openPx, s);
    } else {
      const shadePoints: Point[] = [];
      for (let i = 0; i < 20; i++) {
        const a = i / 20 * Math.PI * 2;
        const sx = lip.shade.cx + Math.cos(a) * lip.shade.rx * m.w;
        const sy = lip.shade.cy + openPx * 0.75 - m.tuck * 2.5 + m.press * 0.8 + Math.sin(a) * lip.shade.ry;
        shadePoints.push([sx, sy]);
      }
      fillWarped(mouthShade, shadePoints, hex(lip.shade.colour), 0.85 + 0.15 * m.tuck, s);
    }
    // 3. The opening, its lower edge, the tongue, the teeth, and a short upper-lip hint.
    if (openPx > 0.4) {
      fillBand(upper, lower, hex(lip.inside), 1, s);
      const edgeTop: Point[] = [];
      const edgeBottom: Point[] = [];
      for (let i = 2; i < lower.length - 2; i++) {
        const th = lip.thick * 0.3;
        edgeTop.push([lower[i][0], lower[i][1] - th]);
        edgeBottom.push([lower[i][0], lower[i][1] + th]);
      }
      fillBand(edgeTop, edgeBottom, hex(lip.colour), 0.45 * Math.min(1, openPx / 3), s);
      drawTongue(m, upper, lower, ts, s);
      drawTeeth(m, upper, lower, ts, s);
      if (lip.soft === undefined) {
        const hintTop: Point[] = [];
        const hintBottom: Point[] = [];
        for (let i = 0; i <= 8; i++) {
          const t = -0.22 + 0.44 * i / 8;
          const x = lip.cx + t * half;
          const y = lip.cy + bendAt(t) - openPx * 0.22 - 2.5 - openPx * 0.1;
          const th = 0.5 * Math.sqrt(Math.max(0, 1 - Math.pow(t / 0.22, 2)));
          hintTop.push([x, y - th]);
          hintBottom.push([x, y + th]);
        }
        fillBand(hintTop, hintBottom, hex(lip.colour), 0.3 * Math.min(1, openPx / 4), s);
      }
    }
    if (lip.soft !== undefined) {
      drawSoftLine(m, upper, ts, s);
      return;
    }
    // 4. The lip line along the upper edge: the character's colour and thickness, tapering, heavier when pressed.
    const ribbonTop: Point[] = [];
    const ribbonBottom: Point[] = [];
    for (let i = 0; i < upper.length; i++) {
      const taper = 0.35 + 0.65 * Math.pow(Math.max(0, 1 - ts[i] * ts[i]), 0.35);
      const th = lip.thick * (1 + 0.45 * m.press) * taper / 2;
      ribbonTop.push([upper[i][0], upper[i][1] - th]);
      ribbonBottom.push([upper[i][0], upper[i][1] + th]);
    }
    fillBand(ribbonTop, ribbonBottom, hex(lip.colour), 1, s);
  }

  // The tongue inside the opening: resting low, raised to a tip (l, t, d, n), or out past the lower teeth (th).
  function drawTongue(m: PoseNumbers, upper: Point[], lower: Point[], ts: number[], s: FaceState): void {
    if (m.tongue < 0.02) {
      return;
    }
    const halfT = 0.62;
    const height = 0.33 + 0.57 * m.tongueY;
    const point = 1 + m.tongueY;
    const tops: Point[] = [];
    const bottoms: Point[] = [];
    const shadeBottom: Point[] = [];
    for (let i = 0; i < lower.length; i++) {
      const across = ts[i] / halfT;
      if (Math.abs(across) >= 1) {
        continue;
      }
      const dome = Math.pow(Math.sqrt(1 - across * across), point);
      const ceiling = upper[i][1] + 0.2;
      let top = lower[i][1] - (lower[i][1] - upper[i][1]) * height * dome * m.tongue;
      if (top < ceiling) {
        top = ceiling;
      }
      const bottom = lower[i][1] + m.tip * 2.4 * dome;
      tops.push([lower[i][0], top]);
      bottoms.push([lower[i][0], bottom]);
      shadeBottom.push([lower[i][0], Math.min(bottom, top + 0.9 * dome)]);
    }
    if (tops.length < 3) {
      return;
    }
    // th: a lower-teeth sliver for the tip to rest on.
    if (m.tip > 0.05) {
      const teethTop: Point[] = [];
      const teethBottom: Point[] = [];
      for (let i = 0; i < lower.length; i++) {
        const across = ts[i] / 0.8;
        if (Math.abs(across) >= 1) {
          continue;
        }
        const h = m.tip * 1.9 * Math.sqrt(1 - across * across);
        teethTop.push([lower[i][0], lower[i][1] - h]);
        teethBottom.push([lower[i][0], lower[i][1]]);
      }
      fillBand(teethTop, teethBottom, hex(lip.teeth), 1, s);
    }
    fillBand(tops, bottoms, hex(lip.tongue), 1, s);
    // A slightly darker band along its top edge, so it reads as a rounded mass.
    fillBand(tops, shadeBottom, hex(darker(lip.tongue, 0.8)), 0.8, s);
  }

  // The teeth: an off-white band from the upper edge and a thinner one on the lower edge, fading toward the corners;
  // together never more than 90 % of the opening.
  function drawTeeth(m: PoseNumbers, upper: Point[], lower: Point[], ts: number[], s: FaceState): void {
    const upShare = m.teeth * m.teethSize;
    const lowShare = m.lowTeeth * m.teethSize;
    if (upShare < 0.01 && lowShare < 0.01) {
      return;
    }
    const upEdge: Point[] = [];
    const lowEdge: Point[] = [];
    for (let i = 0; i < upper.length; i++) {
      const room = lower[i][1] - upper[i][1];
      const fade = Math.sqrt(Math.max(0, 1 - Math.pow(ts[i] / 0.86, 2)));
      let hUp = room * upShare * fade;
      let hLow = room * lowShare * fade;
      const total = hUp + hLow;
      if (total > room * 0.9) {
        const k = room * 0.9 / total;
        hUp = hUp * k;
        hLow = hLow * k;
      }
      upEdge.push([upper[i][0], upper[i][1] + hUp]);
      lowEdge.push([lower[i][0], lower[i][1] - hLow]);
    }
    const shade = hex(darker(lip.teeth, 0.8));
    if (upShare >= 0.01) {
      fillBand(upper, upEdge, hex(lip.teeth), 1, s);
      fillEdgeLine(upEdge, -0.6, shade, 0.7, s);
    }
    if (lowShare >= 0.01) {
      fillBand(lowEdge, lower, hex(lip.teeth), 1, s);
      fillEdgeLine(lowEdge, 0.5, shade, 0.6, s);
    }
  }

  // Painted lips (the girl): the upper lip on the opening's upper edge with a dip, the lower lip hanging from the lower
  // edge (tucking up on f/v), two gloss spots, and the small shadow under the lower lip.
  function drawSoftLips(m: PoseNumbers, upper: Point[], lower: Point[], ts: number[], openPx: number, s: FaceState): void {
    const soft = lip.soft;
    if (soft === undefined) {
      return;
    }
    const upperLip: Point[] = [];
    const lowerLip: Point[] = [];
    for (let i = 0; i < upper.length; i++) {
      const t = ts[i];
      const body = Math.pow(Math.max(0, 1 - t * t), 0.7);
      const dip = 1 - 0.3 * Math.exp(-Math.pow(t / 0.12, 2));
      const upH = soft.upperH + lip.thick * 0.5;
      upperLip.push([upper[i][0], upper[i][1] - upH * body * dip]);
      const narrow = Math.max(0, 1 - Math.pow(t / 0.88, 2));
      const drop = soft.lowerH * Math.sqrt(narrow) * (1 - 0.45 * m.tuck);
      lowerLip.push([lower[i][0], lower[i][1] + drop]);
    }
    const up: Point[] = [];
    for (const p of upperLip) {
      up.push(p);
    }
    for (let i = upper.length - 1; i >= 0; i--) {
      up.push(upper[i]);
    }
    fillWarped(mouthLips, up, hex(soft.upper), 0.95, s);
    const low: Point[] = [];
    for (const p of lower) {
      low.push(p);
    }
    for (let i = lowerLip.length - 1; i >= 0; i--) {
      low.push(lowerLip[i]);
    }
    fillWarped(mouthLips, low, hex(soft.lower), 1, s);
    for (const side of [-0.28, 0.24]) {
      const i = Math.round((side + 1) / 2 * (lower.length - 1));
      const gx = lower[i][0];
      const gy = (lower[i][1] + lowerLip[i][1]) / 2 - soft.lowerH * 0.08;
      const spot: Point[] = [];
      for (let k = 0; k < 12; k++) {
        const a = k / 12 * Math.PI * 2;
        spot.push([gx + Math.cos(a) * lip.halfW * 0.09 * m.w, gy + Math.sin(a) * soft.lowerH * 0.1]);
      }
      fillWarped(mouthLips, spot, hex(soft.gloss), 0.85, s);
    }
    if (soft.shadow !== null) {
      const sh = soft.shadow;
      const points: Point[] = [];
      for (let i = 0; i < 20; i++) {
        const a = i / 20 * Math.PI * 2;
        points.push([sh.cx + Math.cos(a) * sh.rx * m.w, sh.cy + openPx * 0.78 + Math.sin(a) * sh.ry]);
      }
      fillWarped(mouthLips, points, hex(sh.colour), sh.alpha, s);
    }
  }

  // Her lip line: light in the middle, dark toward the corners, ending in small dark dots like her art.
  function drawSoftLine(m: PoseNumbers, upper: Point[], ts: number[], s: FaceState): void {
    const soft = lip.soft;
    if (soft === undefined) {
      return;
    }
    for (let i = 0; i < upper.length - 1; i++) {
      const t = Math.abs((ts[i] + ts[i + 1]) / 2);
      const k = smoothstep(0.5, 0.95, t);
      const colour: number[] = [];
      for (let c = 0; c < 3; c++) {
        colour.push(Math.round(soft.lineMid[c] + (soft.lineCorner[c] - soft.lineMid[c]) * k));
      }
      const th = lip.thick * (0.45 + 0.35 * k) * (1 + 0.45 * m.press) / 2;
      const quad: Point[] = [
        [upper[i][0], upper[i][1] - th], [upper[i + 1][0], upper[i + 1][1] - th],
        [upper[i + 1][0], upper[i + 1][1] + th], [upper[i][0], upper[i][1] + th],
      ];
      fillWarped(mouthLines, quad, hex(colour), 0.9, s);
    }
    for (const p of [upper[0], upper[upper.length - 1]]) {
      const dot: Point[] = [];
      for (let i = 0; i < 10; i++) {
        const a = i / 10 * Math.PI * 2;
        dot.push([p[0] + Math.cos(a) * lip.thick * 0.55, p[1] + Math.sin(a) * lip.thick * 0.45]);
      }
      fillWarped(mouthLines, dot, hex(soft.lineCorner), 1, s);
    }
  }

  // --- build: the parts in draw order, the drawn mouth right after the hidden painted mouth --------------------------

  const after: Record<string, string[]> = { eyelash: ["eyes_half", "eyes_closed"], eyebrow: ["brows_up"] };
  for (const layer of pack.layers) {
    parts.push(await makePart(layer, layer.name, "layer", layer.group, layer.shape, layer.near));
    const extra = after[layer.name];
    if (extra === undefined) {
      continue;
    }
    for (const slotName of extra) {
      const slot = pack.slots[slotName];
      if (slot === undefined || slot.file === null) {
        continue;
      }
      const part = await makePart(slot, slotName, "slot", "head", 0, []);
      parts.push(part);
      slots[slotName] = part;
    }
  }
  for (const part of parts) {
    // The painted mouth stays hidden: the face layer is clean skin there, and the mouth is drawn by code.
    if (part.name === "mouth") {
      part.hidden = true;
    }
    app.stage.addChild(part.mesh);
    if (part.name === "mouth") {
      app.stage.addChild(mouthShade);
      app.stage.addChild(mouthLips);
      app.stage.addChild(mouthLines);
    }
  }

  // --- every frame: the live face; and how fast this phone draws it ------------------------------------------------

  let clock = 0;
  // FM1 A (2026-11-07): the first SETTLE_MS after a start (growing in, pictures loading) never counts as slow.
  let meter = frameMeter(SLOW_FPS, SLOW_SECONDS, SETTLE_MS, performance.now());
  let slowReported = false;
  app.ticker.add(() => {
    const dt = Math.min(app.ticker.deltaMS / 1000, 0.1);
    clock = clock + dt;
    applyState(liveState(clock), dt);
    // Frames per real second; too few for SLOW_SECONDS in a row: the still picture instead (once per rig).
    if (meter.frame(performance.now()) === "slow" && !slowReported) {
      slowReported = true;
      onSlow();
    }
  });

  return {
    view: app.view as HTMLCanvasElement,
    say(words: TimedWord[], lineSeconds: () => number | null): void {
      timeline = buildTimeline(words);
      secondsIn = lineSeconds;
    },
    setCalm(calm: boolean): void {
      motion = 1;
      if (calm) {
        motion = 0;
      }
    },
    run(on: boolean): void {
      if (on) {
        // A fresh start: time spent stopped, and the moment after, never count as slow.
        meter = frameMeter(SLOW_FPS, SLOW_SECONDS, SETTLE_MS, performance.now());
        app.ticker.start();
      } else {
        app.ticker.stop();
      }
    },
    destroy(): void {
      app.destroy(true, { children: true, texture: true, baseTexture: true });
    },
  };
}
