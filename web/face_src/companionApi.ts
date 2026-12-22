/**
 * companionApi.ts - stand-in for the old app's companionApi.ts, so faceRig.ts can be copied unchanged.
 * Only what faceRig.ts imports: the pack types (copied unchanged) and packUrl(faceId, file), here rooted at a folder the
 * page chooses (setPackRoot), because this app serves the art from web/static/private-art/ (never pushed: see .gitignore).
 */

export interface PackLayer {
  name: string;
  group: string;          // head · body · neck · eyes · brows
  z: number;              // how far toward the viewer, in head units
  shape: number;          // how much the layer's own depth bends its mesh on a head turn
  file: string;           // the picture, relative to the pack
  x: number;
  y: number;
  w: number;
  h: number;
  cols: number;
  rows: number;
  near: number[];         // the depth map sampled on the mesh grid
}

export interface PackSlot {
  source: string;
  file: string | null;    // null: no picture, faked on the face (eye squash, brow lift)
  x: number;
  y: number;
  w: number;
  h: number;
  cols: number;
  rows: number;
  z: number;
  area: string;
}

export interface PackLip {
  cx: number;
  cy: number;
  halfW: number;
  thick: number;
  curve: number[];
  colour: number[];
  shade: { cx: number; cy: number; rx: number; ry: number; colour: number[] };
  skin: number[];
  inside: number[];
  teeth: number[];
  tongue: number[];
  maxOpen: number;
  soft?: {
    upperH: number;
    lowerH: number;
    upper: number[];
    lower: number[];
    gloss: number[];
    lineMid: number[];
    lineCorner: number[];
    shadow: { cx: number; cy: number; rx: number; ry: number; colour: number[]; alpha: number } | null;
  };
}

export interface FacePack {
  id: string;
  size: [number, number];
  head: { cx: number; cy: number; hw: number; hh: number };
  neck: { x: number; y: number };
  eyeLine: { cy: number };
  lip: PackLip;
  layers: PackLayer[];
  slots: Record<string, PackSlot>;
  still: string;          // the still picture, relative to the pack
}

let root = "/companions";

export function setPackRoot(folder: string): void {
  root = folder.replace(/\/+$/, "");
}

export function packUrl(faceId: string, file: string): string {
  return `${root}/${faceId}/${file}`;
}
