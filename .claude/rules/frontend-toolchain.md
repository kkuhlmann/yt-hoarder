---
paths:
  - "frontend/package.json"
  - "frontend/tsconfig.json"
  - "frontend/next.config.js"
  - "frontend/eslint.config.mjs"
  - "frontend/postcss.config.js"
  - "frontend/components.json"
  - "frontend/app/globals.css"
  - "frontend/Dockerfile"
  - "Dockerfile.prod"
  - ".github/dependabot.yml"
---

# Frontend toolchain

Upgraded July 2026. The non-obvious parts:

- **Turbopack is the builder** for both `next dev` and `next build`. `--turbopack` is the default in 16, not a flag.
- **Lint is flat config only**: `eslint.config.mjs` + `"lint": "eslint ."`. `next lint` was removed in Next 16 and `.eslintrc.json` is gone — don't reintroduce either.
- **`tsconfig.json` pins `"target": "ES2022"` with an explicit `"useDefineForClassFields": false`.** The second flag looks redundant and is not: Next passes `Boolean(compilerOptions.useDefineForClassFields)` straight to SWC and never derives it from `target`, so a bare `ES2022` would leave tsc assuming define-semantics the emitter doesn't produce. Leave it.
- **Node 24** is the pinned build version in both `frontend/Dockerfile` and `Dockerfile.prod`'s frontend-builder.
- **TypeScript is capped at 6.x, and that is a ceiling rather than a stale pin.** 6.0 is the last release with a JavaScript compiler API; 7.0 is the Go port, and its package exports only `{ version, versionMajorMinor }` — `lib/typescript.js` is gone. `typescript-eslint` (transitively, via `eslint-config-next`) reads `versionMajorMinor` at module load and throws on major ≥ 7, so `npm run lint` cannot start. `tsc --noEmit`, Vitest and `next build` all pass on 7.0 — lint alone is the blocker, which is why the failure looks narrower than it is. `.github/dependabot.yml` therefore ignores typescript majors. The documented `@typescript/typescript6` shim does work, but it costs `experimental.useTypeScriptCli: false` in `next.config.js` (Next 16 defaults that to true and needs a real `typescript/bin/tsc`; the shim ships `bin/tsc6`), and the build then type-checks through the TS 6 API anyway — so it buys a faster `tsc` step and nothing else. Neither 7.0 nor the shim ships `lib/tsserver.js`, so both break an editor's "Use Workspace Version".
- **Next 16 enforces `allowedDevOrigins`** (advisory in 15): cross-origin requests to `/_next/*` and HMR are blocked unless the host is listed. Same-origin page loads send no `Origin` and are never blocked, so in practice this governs **hot reload**. `next.config.js` ships `["**.*"]`, the widest pattern Next's matcher accepts — every IPv4 literal and every dotted name. **A bare `"*"` or `"**"` matches nothing**: `matchWildcardDomain` (`next/dist/server/app-render/csrf-protection`) rejects a single-segment wildcard outright, so "simplifying" the pattern silently blocks everything. Nothing can match a single-label host (`http://nas:3000`) or an IPv6 literal — that is what `ALLOWED_DEV_ORIGINS` (comma-separated) remains for. `localhost` is always allowed by Next itself. Prod is a static export and unaffected.
- **Tailwind is v4 and CSS-first — there is no `tailwind.config.ts`.** The theme lives in an `@theme inline` block at the top of `app/globals.css`; `components.json` carries `"config": ""` to say so. Four things there are load-bearing and easy to undo by accident:
  - **`inline` is mandatory.** It makes each utility emit the *runtime* variable (`.bg-matrix` → `background-color: var(--matrix-green)`) instead of a copy resolved once at `:root`, which is the only reason the 92 `[data-theme]` blocks can still repaint the app. Note `inline` does **not** suppress the `:root` copy of a theme variable — it only changes what utilities reference.
  - **Theme keys must not share a name with a runtime var.** Identical names emit `--x: var(--x)` at `:root`. The theme blocks' shadow vars are called `--glow*` purely so the `--shadow-glow*` keys have something distinct to point at. No `--font-sans`/`--font-mono` keys exist for the same reason — v4 defines both by default and the unlayered theme blocks already override them.
  - **The radius scale is deliberately non-monotonic** (`--radius-xs` > `--radius-sm`). v4 shifted every rounding class one step down (`rounded` → `rounded-sm`), so the values shift one step up to cancel it out and keep the v3 pixels. Don't "fix" it without re-checking 58 call sites across all 92 themes.
  - **v4 emits real `@layer` at-rules; v3 did not.** Unlayered CSS now outranks every Tailwind utility regardless of specificity. The theme blocks, the `.rdp-*`/`.slider-matrix` overrides and the mobile-zoom rule at the bottom of `globals.css` all depend on staying unlayered — moving any of them into a `@layer` silently breaks it. This is also why that mobile rule no longer needs `!important`.
- **`@source` paths in `globals.css` are relative to that file**, i.e. to `frontend/app/` — so it is `../components`, not `../../components`. Combined with `source(none)` they replace v4's automatic detection, which would otherwise walk up to the repo root and scan `backend/`. Get one wrong and those files' classes are silently dropped from the build.
- **React Compiler rules — 10 are deliberately held at `warn`, and that list is a regression net, not a backlog.** `eslint-config-next@16` pulls in `eslint-plugin-react-hooks@7`, which turns the whole React Compiler rule set on as errors; that was 78 findings on arrival, so `reactCompilerRules` in `eslint.config.mjs` downgraded them to be worked off rule by rule. Every rule that ever had a finding — `purity`, `immutability`, `refs`, `set-state-in-effect`, `set-state-in-render` — is now clear and back at `error`. The 10 still listed have **zero** findings in the current tree and stay at `warn` only so a future violation surfaces as a warning to triage rather than an immediate hard build break. **This is intentional, not a broken config** — anything absent from that array keeps the default `error`, so removing a rule from it is how a rule gets promoted. Lint must stay at **0 errors**.
