/// <reference types="vitest/config" />
import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

// Same VERSION_NAME / VERSION_CODE the release workflow passes to Gradle, so the UI can't drift from the APK.
function appVersion(): string {
  const name = process.env.VERSION_NAME || '0.0.0-dev';
  const code = process.env.VERSION_CODE;
  const sha = process.env.GITHUB_SHA?.slice(0, 7);
  const extra = [code && `build ${code}`, sha].filter(Boolean).join(', ');
  return extra ? `${name} (${extra})` : name;
}

export default defineConfig({
  plugins: [svelte()],
  resolve: process.env.VITEST ? { conditions: ['browser'] } : undefined,
  define: {
    __APP_VERSION__: JSON.stringify(appVersion()),
  },
  server: { proxy: { '/api': 'http://127.0.0.1:8765' } },
  test: { environment: 'happy-dom' },
});
