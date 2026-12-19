import { defineConfig } from 'vitest/config';

// Unit tests for the pure logic (brain, data, settings). No Electron, no window.
export default defineConfig({
  test: {
    include: ['tests/**/*.test.ts'],
    environment: 'node',
  },
});
