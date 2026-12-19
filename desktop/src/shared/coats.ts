/**
 * SuJu's coat and eye colour presets (Architecture.md §4.4).
 *
 * COPIED from backend/config/coats.yaml, the single source of truth.
 * A unit test (coats.test.ts) checks this list still matches that file.
 * Later the app can fetch them from the backend (GET /api/settings) instead.
 *
 * Colour format: "AARRGGBB" hex, no '#': alpha FIRST (same as coats.yaml).
 */

export interface CoatPreset {
  id: string;
  label: string;
  furColor: string;
  furShade: string;
}

export interface EyePreset {
  id: string;
  label: string;
  eyeColor: string;
}

export const COATS: readonly CoatPreset[] = [
  { id: 'blue_grey', label: 'Blue-grey', furColor: 'FFA7B4CB', furShade: 'B85D6B8C' },
  { id: 'light_pink', label: 'Light pink', furColor: 'FFFBE1E7', furShade: 'A6C27C93' },
  { id: 'lavender', label: 'Lavender', furColor: 'FFD9CCEE', furShade: 'B07D6A9E' },
  { id: 'cream', label: 'Cream', furColor: 'FFF3ECE3', furShade: '99B3A493' },
  { id: 'snow_white', label: 'Snow white', furColor: 'FFF8F6FA', furShade: '8C9C98B0' },
  { id: 'peach', label: 'Peach', furColor: 'FFF8D6BE', furShade: '99C28F6E' },
  { id: 'charcoal', label: 'Charcoal', furColor: 'FF5E6372', furShade: 'CC23262F' },
];

export const EYES: readonly EyePreset[] = [
  { id: 'ocean_blue', label: 'Ocean blue', eyeColor: 'FF5C8FD6' },
  { id: 'ice_blue', label: 'Ice blue', eyeColor: 'FF9CC9F0' },
  { id: 'emerald', label: 'Emerald', eyeColor: 'FF4FA77A' },
  { id: 'teal', label: 'Teal', eyeColor: 'FF45B3A8' },
  { id: 'hazel', label: 'Hazel', eyeColor: 'FF8A6A4A' },
  { id: 'violet', label: 'Violet', eyeColor: 'FF9B7FD4' },
  { id: 'rose', label: 'Rose', eyeColor: 'FFE48AA8' },
  { id: 'silver_white', label: 'Silver-white', eyeColor: 'FFDCE3EE' },
];

export const DEFAULT_COAT_ID = 'blue_grey';
export const DEFAULT_EYES_ID = 'ocean_blue';

export interface PetColors {
  furColor: string;
  furShade: string;
  eyeColor: string;
}

/** The three colours for a coat id + eye id (unknown ids fall back to the defaults). */
export function resolveColors(coatId: string, eyesId: string): PetColors {
  const coat = COATS.find((c) => c.id === coatId) ?? COATS[0];
  const eyes = EYES.find((e) => e.id === eyesId) ?? EYES[0];
  return { furColor: coat.furColor, furShade: coat.furShade, eyeColor: eyes.eyeColor };
}

/**
 * "AARRGGBB" text → the number the Rive web runtime wants for a colour
 * property (0xAARRGGBB, see the Rive docs: `colorProperty.value = 0xFF000000`).
 * A 6-digit "RRGGBB" is treated as fully opaque. Bad input → opaque black.
 */
export function argbToNumber(argb: string): number {
  const hex = (argb ?? '').trim().replace(/^#/, '').toUpperCase();
  if (/^[0-9A-F]{8}$/.test(hex)) return parseInt(hex, 16) >>> 0;
  if (/^[0-9A-F]{6}$/.test(hex)) return parseInt(`FF${hex}`, 16) >>> 0;
  return 0xff000000;
}
