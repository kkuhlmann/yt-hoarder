---
paths:
  - "frontend/**/*.test.ts"
  - "frontend/**/*.test.tsx"
  - "frontend/vitest.config.ts"
  - "docker-compose.dev.yml"
---

# Frontend tests

Frontend tests run via **Vitest** — `task frontend:test`, or `npm test` from `frontend/`. Tests
are **co-located** next to their source as `*.test.ts` / `*.test.tsx`.

- **`environment: "node"` is the default** (`vitest.config.ts`); a file that touches the DOM opts
  in per-file with a `// @vitest-environment jsdom` docblock as its first line.
  `environmentMatchGlobs` was removed in Vitest 4, and the current file count doesn't justify a
  `projects` config.
- **Globals are off** — every test imports `describe`/`it`/`expect`/`vi`/etc. explicitly from
  `"vitest"`. That is what keeps `tsconfig.json` untouched (no `"types": ["vitest/globals"]`
  needed). Test files still sit under `tsconfig.json`'s `**/*.ts(x)` include glob like every other
  file, so they're checked by the same `next build` type-check as app code — a type error in a
  test fails the build exactly like one anywhere else.
- **RTL's automatic `cleanup()` never registers with globals off** — its `afterEach` guard probes
  for a *global* `afterEach`, which doesn't exist here. Every jsdom test file must call
  `cleanup()` from its own explicit `afterEach`, or DOM/mounted state leaks into the next test in
  that file.
- **Never assert exact output of locale-dependent formatting** (anything through
  `toLocaleString`) — CI's ICU/locale/TZ differs from a dev machine's. Assert shape with a regex
  instead, e.g. `/^in 4m \(.+\)$/`.
- **The anonymous `node_modules` volume trap:** `docker-compose.dev.yml` mounts `./frontend:/app`
  plus an anonymous `/app/node_modules` volume that masks the host directory, so after editing
  `package.json` the container keeps the old `node_modules` (`vitest: not found`) until `task
  frontend:install` runs `npm install` into the volume — the lockfile writes back through the
  bind mount, `node_modules` doesn't.
