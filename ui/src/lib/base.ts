// A link holder's pages live under /v/<link secret>/, the owner's at the root. Everything the UI
// fetches or links to goes through here, so a link's pages, requests and live view stay inside the
// link, and the server answers each one as that link's grant.

const LINK = /^\/v\/[^/]+/.exec(window.location.pathname);

/** The path prefix of a link's pages, or "" for the owner. */
export const BASE = LINK ? LINK[0] : "";

/** True on a link's pages: whoever is looking holds that link's grant and nothing more. */
export const ON_LINK = BASE !== "";

/** An app path such as /walks/abc, inside the link when on one. Already prefixed paths pass through. */
export function withBase(path: string): string {
  if (!BASE || !path.startsWith("/") || path === BASE || path.startsWith(`${BASE}/`) || path.startsWith(`${BASE}?`)) {
    return path;
  }
  return BASE + path;
}

/** The app path of a location's path, without the link's prefix. */
export function stripBase(path: string): string {
  if (!BASE || (path !== BASE && !path.startsWith(`${BASE}/`))) return path;
  return path.slice(BASE.length) || "/";
}
