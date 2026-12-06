import cloudflare from '@cloudflare/oxlint-config';
import { defineConfig } from 'oxlint';

export default defineConfig({
  extends: [cloudflare],
  env: cloudflare.env,
  ignorePatterns: cloudflare.ignorePatterns,
  rules: {
    'curly': 'off',
    'no-console': 'off',
    'unicorn/prefer-import-meta-properties': 'off',
    'typescript/no-misused-promises': 'off',
  },
});
