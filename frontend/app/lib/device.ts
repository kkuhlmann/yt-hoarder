/**
 * A desktop browser: not iOS/iPadOS and not a touch (coarse-pointer) device.
 *
 * The audio visualizer's safety gate (see `useAudioAnalyser`) and the device recorded
 * with each play-history session both use it.
 */
export function isDesktop(): boolean {
  if (typeof navigator === "undefined") return false
  const ua = navigator.userAgent
  const iOS =
    /iP(hone|od|ad)/.test(ua) ||
    // iPadOS 13+ reports as desktop Safari on "MacIntel"; touch points reveal it.
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1)
  if (iOS) return false
  return !window.matchMedia?.("(pointer: coarse)")?.matches
}
