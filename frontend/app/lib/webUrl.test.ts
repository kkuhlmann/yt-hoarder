import { describe, expect, it } from "vitest"

import { isWebUrl } from "./webUrl"

describe("isWebUrl", () => {
  it.each(["https://www.youtube.com/watch?v=abc", "http://example.com/a", "HTTPS://EXAMPLE.COM"])(
    "takes the web address %s",
    (url) => {
      expect(isWebUrl(url)).toBe(true)
    }
  )

  it.each([
    "upload:3:9f2c",
    "upload:3:9f2c?t=12",
    "ftp://example.com/a",
    "javascript:alert(1)",
    "example.com",
    "",
    null,
    undefined,
  ])("refuses %s", (url) => {
    expect(isWebUrl(url)).toBe(false)
  })
})
