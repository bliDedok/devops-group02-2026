import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    environment: 'node',
    globals: true,
    include: ['tests/**/*.test.js'],
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json-summary', 'html'],
      reportsDirectory: './coverage',
      thresholds: { statements: 70 },
      include: ['src/**/*.js'],
      exclude: ['src/server.js', 'src/worker.js', 'src/db/migrate.js']
    }
  }
});
