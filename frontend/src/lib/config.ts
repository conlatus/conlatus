/**
 * Single source of truth for the API base path used by browser code.
 *
 * - If `NEXT_PUBLIC_API_URL` is set (e.g. https://api.example.com), calls go
 *   directly to that origin.
 * - Otherwise calls go to the same-origin proxy `/api/backend`, which
 *   `next.config.mjs` rewrites to the backend. This keeps requests first-party
 *   (cookies work), avoids hard-coded localhost URLs, and makes previews and
 *   container deploys work without extra configuration.
 */
export const API_BASE_URL: string =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/+$/, "") || "/api/backend";

/** Build an absolute API URL for a given path (path should start with "/"). */
export function apiUrl(path: string): string {
  return `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`;
}
