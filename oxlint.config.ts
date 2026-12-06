import cloudflare from '@cloudflare/oxlint-config';
import { defineConfig } from 'oxlint';

export default defineConfig({
  extends: [cloudflare],
  env: cloudflare.env,
  ignorePatterns: cloudflare.ignorePatterns,
  rules: {
    'unicorn/prefer-import-meta-properties': 'off',
    'typescript/no-misused-promises': 'off',
  },
  overrides: [
    {
      files: ['tools/branding/export.mjs'],
      // The CLI exporter prints a completion message for its operator.
      rules: { 'no-console': 'off' },
    },
  ],
});
