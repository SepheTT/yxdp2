import { fileURLToPath } from 'node:url';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
export default {
  cacheDir: join(tmpdir(), 'yxdp2-fixed-workflow-vitest'),
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  esbuild: { jsx: 'automatic' },
  test: { environment: 'jsdom', include: ['tests/fixed-workflow-readonly.vitest.jsx'] },
};
