import { readFileSync } from "node:fs"
import path from "node:path"
import { describe, expect, it } from "vitest"
import {
  composite,
  contrast,
  parseThemes,
  resolveColor,
  THEME_PAIRS,
  type RGBA,
} from "./themeContrast"
import { GEO_DEFAULT_COLORS } from "./geoColors"

const css = readFileSync(path.join(__dirname, "../globals.css"), "utf8")
const themes = parseThemes(css)

// Pairs a theme can't meet through its variables, overridden by a rule at the end of
// globals.css instead. --status-error tints its own button background, and on these
// mid-tone themes no shade of it reads on that tint, so their destructive button is solid.
const STATIC_EXCEPTIONS: Record<string, string[]> = {
  irix: ["--status-error"],
  lisafrank: ["--status-error"],
  nextstep: ["--status-error"],
}

// Themes whose button colours have not been raised to AA yet. Each theme-fix task
// removes its themes from this set; it must end empty.
const PENDING_THEMES = new Set<string>([
  "amber", "apple2", "atari", "bios", "blueprint", "borland", "catppuccin", "cyberpunk", "discord",
  "doom", "dracula", "flash", "forest", "gameboy", "gruvbox", "highcontrast", "ibm3270", "irc",
  "monokai", "newgrounds", "nightowl", "nord", "ocean", "onedark", "oregon", "outrun", "pipboy",
  "rave", "solarized-dark", "spectrum", "spotify", "sunset", "synthwave", "teletext", "tron",
  "ubuntu", "vaporwave", "virtualboy", "winamp",
])

describe("colour helpers", () => {
  it("measures WCAG contrast", () => {
    expect(contrast([0, 0, 0, 1], [255, 255, 255, 1])).toBeCloseTo(21, 2)
    expect(contrast([12, 34, 56, 1], [12, 34, 56, 1])).toBe(1)
  })

  it("resolves the colour syntaxes the themes use", () => {
    expect(resolveColor("#0f0", {})).toEqual([0, 255, 0, 1])
    expect(resolveColor("#00FF41", {})).toEqual([0, 255, 65, 1])
    expect(resolveColor("#00000080", {})?.[3]).toBeCloseTo(0.5, 2)
    expect(resolveColor("rgba(0, 255, 65, 0.4)", {})).toEqual([0, 255, 65, 0.4])
    expect(resolveColor("142 100% 50%", {})).toEqual([0, 255, 94, 1])
    expect(resolveColor("teal", {})).toEqual([0, 128, 128, 1])
    expect(resolveColor("var(--a)", { "--a": "#fff" })).toEqual([255, 255, 255, 1])
    expect(resolveColor("linear-gradient(180deg, #fff 0%, #000 100%)", {})).toBeNull()
  })

  it("composites a translucent colour over an opaque one", () => {
    const out = composite([255, 255, 255, 0.5], [0, 0, 0, 1])
    expect(out.map(Math.round)).toEqual([128, 128, 128, 1])
  })
})

describe("theme parsing", () => {
  it("finds every theme block", () => {
    const ids = Object.keys(themes)
    expect(ids).toHaveLength(92)
    expect(ids).toEqual(expect.arrayContaining(["matrix", "win98", "ocean", "solarized-light"]))
    expect(themes.win98["--bg-void"]).toBe("#008080")
  })
})

type Failure = { fg: string; bg: string; ratio: number; min: number; colours: [string, string] }

function failuresFor(theme: string): Failure[] {
  const vars = themes[theme]
  const out: Failure[] = []
  const hex = (c: RGBA) => "#" + c.slice(0, 3).map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")
  for (const pair of THEME_PAIRS) {
    if (STATIC_EXCEPTIONS[theme]?.includes(pair.fg)) continue
    const fg = resolveColor(vars[pair.fg] ?? "", vars)
    const base = resolveColor(vars["--bg-void"] ?? "", vars)
    if (!fg || !base) continue
    for (const bgVar of pair.bg) {
      const raw = resolveColor(vars[bgVar] ?? "", vars)
      if (!raw) continue
      let bg = composite(raw, composite(base, [255, 255, 255, 1]))
      if (pair.tint) {
        const tint = resolveColor(vars[pair.tint.color] ?? "", vars)
        if (tint) bg = composite([tint[0], tint[1], tint[2], pair.tint.alpha], bg)
      }
      const ratio = contrast(composite(fg, bg), bg)
      if (ratio < pair.min) {
        out.push({ fg: pair.fg, bg: bgVar, ratio: Math.round(ratio * 100) / 100, min: pair.min, colours: [hex(fg), hex(bg)] })
      }
    }
  }
  return out
}

describe("geocities defaults", () => {
  // ThemePicker applies GEO_DEFAULT_COLORS at runtime, so the CSS fallback must match them
  // or the contrast checked here is not what anyone sees.
  it("match between the theme block and ThemePicker", () => {
    expect(themes.geocities["--geo-primary"]).toBe(GEO_DEFAULT_COLORS.primary)
    expect(themes.geocities["--geo-secondary"]).toBe(GEO_DEFAULT_COLORS.secondary)
    expect(themes.geocities["--geo-accent"]).toBe(GEO_DEFAULT_COLORS.accent)
  })
})

describe("button colour pairs meet WCAG AA", () => {
  it.each(Object.keys(themes))("%s", (theme) => {
    const failures = failuresFor(theme)
    if (PENDING_THEMES.has(theme)) {
      expect(failures.length, `${theme} now passes: remove it from PENDING_THEMES`).toBeGreaterThan(0)
      return
    }
    expect(failures).toEqual([])
  })

  it.each(Object.keys(STATIC_EXCEPTIONS))("%s overrides its destructive button", (theme) => {
    const rule = new RegExp(`\\[data-theme="${theme}"\\] button\\.bg-status-error\\\\/20[^{]*\\{[^}]*background-color`)
    expect(css).toMatch(rule)
  })

  it("PENDING_THEMES names only real themes", () => {
    for (const t of PENDING_THEMES) expect(Object.keys(themes)).toContain(t)
  })
})
