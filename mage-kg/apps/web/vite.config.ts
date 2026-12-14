import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import { tanstackRouter } from '@tanstack/router-plugin/vite'
import react from '@vitejs/plugin-react'
import { configDefaults, defineConfig } from 'vitest/config'
import budget from './bundle-budget.json' with { type: 'json' }
import { bundleBudget } from './bundleBudget.ts'
import { devServer } from './devServer.ts'
import { isAbortAfterAnswer } from './vitestErrors.ts'

export default defineConfig({
  plugins: [
    tanstackRouter({
      target: 'react',
      autoCodeSplitting: true,
      routeFileIgnorePattern: '\\.test\\.',
    }),
    react(),
    tailwindcss(),
    bundleBudget(budget),
  ],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  build: {
    rolldownOptions: {
      output: {
        // Vendor chunks keep the entry chunk under its budget (bundle-budget.json) and cache across
        // app releases.
        codeSplitting: {
          groups: [
            { name: 'vendor-base-ui', test: /node_modules[\\/]@base-ui[\\/]/ },
            { name: 'vendor-cmdk', test: /node_modules[\\/]cmdk[\\/]/ },
            {
              name: 'vendor-tanstack',
              test: /node_modules[\\/]@tanstack[\\/]/,
            },
            {
              name: 'vendor-react',
              test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/,
            },
          ],
        },
      },
    },
  },
  // The layout worker is a module worker (`{ type: 'module' }`), so its file is an ES module.
  worker: { format: 'es' },
  clearScreen: false,
  server: devServer(process.env),
  test: {
    // msw 3 can throw, out of reach of any test, when an unmounted app aborts a request it had
    // just answered (see vitestErrors.ts). Nothing else is silenced.
    onUnhandledError: (error) =>
      isAbortAfterAnswer(error) ? false : undefined,
    // The dev-server options run in Node and are tested against real local servers; everything
    // else is browser code, tested in jsdom with msw standing in for the API.
    projects: [
      {
        extends: true,
        test: {
          name: 'browser',
          environment: 'jsdom',
          setupFiles: ['./src/test/setup.ts'],
          globals: false,
          // Longer than the 5 s waits of src/test/setup.ts, so a wait fails with its own error.
          testTimeout: 15_000,
          exclude: [
            ...configDefaults.exclude,
            'e2e/**',
            'devServer.test.ts',
            'vitestErrors.test.ts',
            'bundleBudget.test.ts',
            'graphTokens.test.ts',
            'layoutWorkerBuild.test.ts',
          ],
        },
      },
      {
        extends: true,
        test: {
          name: 'node',
          environment: 'node',
          globals: false,
          include: [
            'devServer.test.ts',
            'vitestErrors.test.ts',
            'bundleBudget.test.ts',
            'graphTokens.test.ts',
            'layoutWorkerBuild.test.ts',
          ],
        },
      },
    ],
  },
})
