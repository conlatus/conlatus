/**
 * seb.ts — Safe Exam Browser detection utilities.
 *
 * Supports:
 * 1. Development Bypass (NEXT_PUBLIC_BYPASS_SEB_CHECK=true or ?bypass=true)
 * 2. User-Agent substring match (case-insensitive "seb")
 * 3. Start URL parameter (?via=seb)
 */

/** Returns true when the current browser is Safe Exam Browser or bypass mode is active. */
export function isSEB(): boolean {
  if (typeof window === "undefined") return false;

  // Signal 0: Development bypass flag in env or query param
  const isBypassed =
    process.env.NEXT_PUBLIC_BYPASS_SEB_CHECK === "true" ||
    new URLSearchParams(window.location.search).get("bypass") === "true";

  if (isBypassed) {
    // eslint-disable-next-line no-console
    console.log(
      "[SEB detection] BYPASS_SEB_CHECK is active — permitting standard browser (Chrome) for local development."
    );
    return true;
  }

  const ua = navigator.userAgent;

  // Always log the UA to the console so developers can see what SEB sends.
  // eslint-disable-next-line no-console
  console.log("[SEB detection] navigator.userAgent:", ua);

  // Signal 1: case-insensitive UA match (covers "SEB/3.x", "seb/...", etc.)
  if (ua.toLowerCase().includes("seb")) {
    // eslint-disable-next-line no-console
    console.log("[SEB detection] matched via user-agent");
    return true;
  }

  // Signal 2: page was opened via the SEB Start URL (?via=seb query param).
  const params = new URLSearchParams(window.location.search);
  if (params.get("via") === "seb") {
    // eslint-disable-next-line no-console
    console.log("[SEB detection] matched via ?via=seb query param");
    return true;
  }

  // eslint-disable-next-line no-console
  console.log("[SEB detection] NOT inside SEB");
  return false;
}
