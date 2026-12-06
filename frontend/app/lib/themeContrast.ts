/**
 * Static contrast checks over the `[data-theme]` blocks in `app/globals.css`.
 *
 * Only the theme variables are modelled: gradients, `color-mix()` and the per-theme
 * override rules at the end of `globals.css` resolve to `null` and are skipped, so a
 * pass here is necessary but not sufficient. The browser audit under
 * `docs/superpowers/plans/2026-12-05-theme-button-contrast/audit/` measures what renders.
 */

export type RGBA = [number, number, number, number]

const NAMED: Record<string, RGBA> = {
  black: [0, 0, 0, 1],
  white: [255, 255, 255, 1],
  red: [255, 0, 0, 1],
  yellow: [255, 255, 0, 1],
  navy: [0, 0, 128, 1],
  teal: [0, 128, 128, 1],
  silver: [192, 192, 192, 1],
  gray: [128, 128, 128, 1],
  grey: [128, 128, 128, 1],
  transparent: [0, 0, 0, 0],
}

export function parseThemes(css: string): Record<string, Record<string, string>> {
  const themes: Record<string, Record<string, string>> = {}
  const block = /^\[data-theme="([a-z0-9-]+)"\](?:, :root)? \{([^}]*)\}/gm
  for (const [, id, body] of css.matchAll(block)) {
    const vars: Record<string, string> = {}
    for (const [, name, value] of body.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+);/g)) vars[name] = value.trim()
    themes[id] = vars
  }
  return themes
}

function hslToRgb(h: number, s: number, l: number): [number, number, number] {
  const k = (n: number) => (n + h / 30) % 12
  const a = s * Math.min(l, 1 - l)
  const f = (n: number) => l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)))
  return [Math.round(f(0) * 255), Math.round(f(8) * 255), Math.round(f(4) * 255)]
}

export function resolveColor(value: string, vars: Record<string, string>): RGBA | null {
  const v = value.trim()
  const ref = v.match(/^var\((--[a-z0-9-]+)\)$/)
  if (ref) return vars[ref[1]] && !vars[ref[1]].startsWith("var(") ? resolveColor(vars[ref[1]], vars) : null

  const hex = v.match(/^#([0-9a-f]{3,8})$/i)
  if (hex) {
    let h = hex[1]
    if (h.length === 3 || h.length === 4) h = [...h].map((c) => c + c).join("")
    if (h.length !== 6 && h.length !== 8) return null
    const n = (i: number) => parseInt(h.slice(i, i + 2), 16)
    return [n(0), n(2), n(4), h.length === 8 ? n(6) / 255 : 1]
  }

  const rgb = v.match(/^rgba?\(([^)]+)\)$/)
  if (rgb) {
    const p = rgb[1].split(/[\s,/]+/).filter(Boolean).map(Number)
    return [p[0], p[1], p[2], p[3] ?? 1]
  }

  const hsl = v.match(/^(-?[\d.]+) ([\d.]+)% ([\d.]+)%$/)
  if (hsl) return [...hslToRgb(Number(hsl[1]), Number(hsl[2]) / 100, Number(hsl[3]) / 100), 1]

  return NAMED[v.toLowerCase()] ?? null
}

export function composite(top: RGBA, under: RGBA): RGBA {
  const a = top[3]
  return [0, 1, 2].map((i) => top[i] * a + under[i] * (1 - a)).concat(1) as RGBA
}

function luminance([r, g, b]: RGBA): number {
  const f = (c: number) => {
    const s = c / 255
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
}

export function contrast(a: RGBA, b: RGBA): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

export type ThemePair = { fg: string; bg: string[]; tint?: { color: string; alpha: number }; min: number }

/**
 * Text/background variable pairs that buttons render with. Translucent backgrounds sit on
 * `--bg-void`; no button sits on `--bg-void` itself, since the add-forms are on a card.
 * The nav is `--bg-terminal` at 95%, so `--bg-terminal` stands in for it (`--nav-bg` is unused).
 * Tinted buttons (`bg-matrix/20`, `bg-status-error/20`) sit on cards and dialogs, so the
 * tint is checked there; `--bg-surface` carries those colours as plain text, and
 * `--bg-elevated` only as the card action icons, which need 3:1.
 */
export const THEME_PAIRS: ThemePair[] = [
  { fg: "--text-muted", bg: ["--bg-terminal", "--bg-surface", "--card-bg"], min: 4.5 },
  { fg: "--text-secondary", bg: ["--bg-terminal", "--bg-surface", "--bg-elevated"], min: 4.5 },
  { fg: "--text-primary", bg: ["--bg-terminal", "--bg-surface", "--bg-elevated"], min: 4.5 },
  { fg: "--matrix-green", bg: ["--bg-terminal"], tint: { color: "--matrix-green", alpha: 0.2 }, min: 4.5 },
  { fg: "--matrix-green", bg: ["--bg-terminal", "--bg-surface"], min: 4.5 },
  { fg: "--matrix-green", bg: ["--bg-elevated"], min: 3 },
  { fg: "--status-error", bg: ["--bg-terminal", "--dialog-bg"], tint: { color: "--status-error", alpha: 0.2 }, min: 4.5 },
  { fg: "--status-error", bg: ["--bg-terminal", "--bg-surface", "--dialog-bg"], min: 4.5 },
  { fg: "--status-error", bg: ["--bg-elevated"], min: 3 },
  { fg: "--primary-foreground", bg: ["--primary"], min: 4.5 },
  { fg: "--status-warning", bg: ["--card-bg", "--bg-terminal"], min: 3 },
  { fg: "--text-primary", bg: ["--bg-terminal"], tint: { color: "--status-warning", alpha: 0.2 }, min: 4.5 },
]

type TintedColour = "--status-error" | "--matrix-green"

/**
 * Themes whose tinted buttons (`bg-status-error/20`, `bg-matrix/20`) a rule at the end of
 * `globals.css` draws solid, because no shade of the colour reads on its own tint without
 * losing its hue. Their tinted pair isn't checked; their plain pairs still are.
 */
export const SOLID_BUTTONS: Record<string, TintedColour[]> = {
  cde: ["--matrix-green"],
  irix: ["--status-error", "--matrix-green"],
  kazaa: ["--status-error", "--matrix-green"],
  lavender: ["--matrix-green"],
  lisafrank: ["--status-error"],
  minecraft: ["--status-error", "--matrix-green"],
  napster: ["--status-error", "--matrix-green"],
  neopets: ["--status-error"],
  nextstep: ["--status-error"],
  nord: ["--status-error"],
}

export function pairsFor(theme: string): ThemePair[] {
  const solid = SOLID_BUTTONS[theme] ?? []
  return THEME_PAIRS.filter((p) => !(p.tint && solid.includes(p.fg as TintedColour)))
}
