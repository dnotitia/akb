import type { MarkdownLinkUrlNormalizer } from './types.js'

const BARE_DOMAIN = /^[\w.-]+\.[a-z]{2,}(?:[/:?#]|$)/i
const SAFE_SCHEME = /^(?:https?|mailto|tel|akb):/i
const URL_SCHEME = /^[a-z][a-z\d+.-]*:/i
// Browsers skip leading control characters and spaces, and drop tabs and
// newlines anywhere, before reading a scheme. Removing every control and
// whitespace character covers those spellings of a blocked scheme.
const IGNORED_URL_CHARACTERS = /[\p{Cc}\s]/gu
const PROTOCOL_RELATIVE = /^[/\\]{2}/

/**
 * Normalize the product-neutral set of link destinations accepted by the
 * popup. Products may provide a stricter or canonicalizing policy to the
 * popup; this default still rejects active-content and protocol-relative URLs.
 */
export const normalizeMarkdownLinkUrl: MarkdownLinkUrlNormalizer = raw => {
  const trimmed = raw.trim()
  if (!trimmed || trimmed.startsWith('//')) return null

  const withScheme = BARE_DOMAIN.test(trimmed) ? `https://${trimmed}` : trimmed
  if (withScheme.startsWith('/') || withScheme.startsWith('#') || withScheme.startsWith('?')) {
    return withScheme
  }
  return SAFE_SCHEME.test(withScheme) ? withScheme : null
}

/**
 * Whether an authored link destination may render as a navigable href: a
 * relative URL or one of the popup's safe schemes. Protocol-relative URLs and
 * every other scheme, such as `javascript:` or `data:`, are refused.
 */
export function isAllowedMarkdownLinkUrl(url: string): boolean {
  const parsed = url.replace(IGNORED_URL_CHARACTERS, '')
  if (PROTOCOL_RELATIVE.test(parsed)) return false
  return !URL_SCHEME.test(parsed) || SAFE_SCHEME.test(parsed)
}
