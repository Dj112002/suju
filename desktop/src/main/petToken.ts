/**
 * Read the backend's pet token from ~/.suju/pet_token (made by the backend on start,
 * see backend/app/auth/pet_token.py). It is sent as `Authorization: Bearer <token>`
 * to http://127.0.0.1 only, and gives read-only access to /api/summary and /api/stream.
 *
 * The token is never copied into the settings file or logs. A file that other users
 * could read (group/other permission bits set) is refused: the backend makes it 600.
 */
import { readFileSync, statSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export const PET_TOKEN_FILE = path.join(os.homedir(), '.suju', 'pet_token');

/** Small file-system surface, so tests can fake it. */
export interface TokenFs {
  statSync(file: string): { mode: number; isFile(): boolean };
  readFileSync(file: string, encoding: 'utf8'): string;
}

const realFs: TokenFs = { statSync, readFileSync };

export type TokenResult =
  | { ok: true; token: string }
  | { ok: false; reason: 'missing' | 'not-private' | 'not-a-file' | 'bad-content' };

export function readPetToken(file: string = PET_TOKEN_FILE, fs: TokenFs = realFs): TokenResult {
  let info: { mode: number; isFile(): boolean };
  try {
    info = fs.statSync(file);
  } catch {
    return { ok: false, reason: 'missing' }; // backend not started yet
  }
  if (!info.isFile()) return { ok: false, reason: 'not-a-file' };
  // Windows has no Unix permission bits, so only check them elsewhere.
  if (process.platform !== 'win32' && (info.mode & 0o077) !== 0) return { ok: false, reason: 'not-private' };
  let token: string;
  try {
    token = fs.readFileSync(file, 'utf8').trim();
  } catch {
    return { ok: false, reason: 'missing' };
  }
  // The backend writes token_urlsafe(32): 43 characters of A-Z a-z 0-9 - _
  if (!/^[A-Za-z0-9_-]{32,256}$/.test(token)) return { ok: false, reason: 'bad-content' };
  return { ok: true, token };
}
