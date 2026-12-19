/**
 * Pick the spending data source from the settings, with environment
 * variables able to override them (handy for testing):
 *
 *   SUJU_DATA=mock|http     which source to use
 *   SUJU_PORT=8765          backend port (http only)
 *   SUJU_API_TOKEN=...      bearer token to use instead of ~/.suju/pet_token (never saved to disk)
 *   SUJU_MOCK_SPEED=20      make the demo data 20× faster
 */
import type { DesktopSettings } from '../shared/settings';
import type { SpendSource, SpendSourceKind } from '../shared/spend';
import { HttpSpendSource } from './httpSource';
import { MockSpendSource } from './mockSource';

export interface SourceChoice {
  kind: SpendSourceKind;
  port: number;
  token?: string;
  mockSpeed: number;
}

/**
 * Work out which source to use (pure, so it can be tested). `petToken` is the token
 * read from ~/.suju/pet_token (src/main/petToken.ts); SUJU_API_TOKEN overrides it.
 */
export function chooseSource(
  settings: DesktopSettings,
  env: Record<string, string | undefined>,
  petToken?: string,
): SourceChoice {
  const token = env.SUJU_API_TOKEN || petToken;
  const envKind = env.SUJU_DATA === 'mock' || env.SUJU_DATA === 'http' ? env.SUJU_DATA : undefined;
  const envPort = Number(env.SUJU_PORT);
  const speed = Number(env.SUJU_MOCK_SPEED);
  return {
    kind: envKind ?? settings.dataSource.kind,
    port: Number.isInteger(envPort) && envPort >= 1 && envPort <= 65535 ? envPort : settings.dataSource.port,
    ...(token ? { token } : {}),
    mockSpeed: Number.isFinite(speed) && speed > 0 ? Math.min(speed, 200) : 1,
  };
}

export function createSource(choice: SourceChoice): SpendSource {
  if (choice.kind === 'http') {
    return new HttpSpendSource({
      port: choice.port,
      ...(choice.token ? { token: choice.token } : {}),
    });
  }
  return new MockSpendSource({ speed: choice.mockSpeed });
}
