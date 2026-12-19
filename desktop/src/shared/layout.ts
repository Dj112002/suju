/**
 * Where things go on the stage: SuJu's "touchable" area, and where the
 * speech bubble and the cost panel sit next to her without leaving the screen.
 * Pure maths, so it is unit-tested.
 */
import { PET_BOX, type Point, type Rect, type Size } from './brain/types';

/** The part of SuJu's box that is actually SuJu (ears to feet, body wide). */
export function petHitRect(box: Point, petSize: number): Rect {
  const bodyW = petSize * PET_BOX.bodyWidth;
  return {
    x: box.x + (petSize - bodyW) / 2,
    y: box.y + petSize * PET_BOX.earsTopY,
    width: bodyW,
    height: petSize * (PET_BOX.groundY - PET_BOX.earsTopY),
  };
}

export function contains(rect: Rect | null, p: Point): boolean {
  return !!rect && p.x >= rect.x && p.x <= rect.x + rect.width && p.y >= rect.y && p.y <= rect.y + rect.height;
}

const GAP = 8;
const MARGIN = 6;

function clamp(v: number, lo: number, hi: number): number {
  return Math.min(Math.max(v, lo), Math.max(lo, hi));
}

/**
 * Place a box of `size` next to SuJu: above her head if it fits, otherwise
 * below her feet, otherwise beside her. Always kept inside the stage.
 */
export function placeNearPet(box: Point, petSize: number, size: Size, stage: Size): Point {
  const hit = petHitRect(box, petSize);
  const centreX = hit.x + hit.width / 2;
  const x = clamp(centreX - size.width / 2, MARGIN, stage.width - size.width - MARGIN);

  const aboveY = hit.y - GAP - size.height;
  if (aboveY >= MARGIN) return { x, y: aboveY };

  const belowY = hit.y + hit.height + GAP;
  if (belowY + size.height <= stage.height - MARGIN) return { x, y: belowY };

  // Not enough room above or below: go beside her, on the roomier side.
  const roomRight = stage.width - (hit.x + hit.width);
  const sideX = roomRight >= hit.x ? hit.x + hit.width + GAP : hit.x - GAP - size.width;
  return {
    x: clamp(sideX, MARGIN, stage.width - size.width - MARGIN),
    y: clamp(hit.y, MARGIN, stage.height - size.height - MARGIN),
  };
}
