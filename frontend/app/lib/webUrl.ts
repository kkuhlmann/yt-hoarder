export function isWebUrl(url: string | null | undefined): boolean {
  return /^https?:\/\//i.test(url ?? "")
}
