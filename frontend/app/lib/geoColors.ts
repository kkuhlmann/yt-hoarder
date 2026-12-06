/**
 * The GeoCities theme's default colours. ThemePicker applies them at runtime, and the
 * `[data-theme="geocities"]` block in globals.css repeats them as its fallback; the
 * theme contrast test holds the two equal. `primary` is also the theme's text accent, so
 * it is dark enough to read on the pale surfaces it tints.
 */
export const GEO_DEFAULT_COLORS = {
  primary: "#b20e67",
  secondary: "#ffff00",
  accent: "#00bfff",
}

const RETIRED_DEFAULT_PRIMARY = "#ff1493"

export type GeoColors = typeof GEO_DEFAULT_COLORS

/**
 * Reads the colours ThemePicker saved, filling gaps from the defaults. A stored primary equal
 * to the retired default becomes the current one: the picker saves all three colours whenever
 * any changes, so that value is almost never a choice.
 */
export function parseStoredGeoColors(raw: string | null): GeoColors {
  if (!raw) return GEO_DEFAULT_COLORS
  try {
    const stored = { ...GEO_DEFAULT_COLORS, ...JSON.parse(raw) }
    if (stored.primary.toLowerCase() === RETIRED_DEFAULT_PRIMARY) stored.primary = GEO_DEFAULT_COLORS.primary
    return stored
  } catch {
    return GEO_DEFAULT_COLORS
  }
}
