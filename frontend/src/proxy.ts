import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

/**
 * Edge guard for the admin area.
 *
 * Next.js 16 renamed the `middleware` file convention to `proxy`. This only
 * performs a cheap "is there a session cookie?" check to avoid rendering the
 * dashboard for anonymous visitors. Authorization is *always* re-verified
 * server-side by the API on every request — never rely on this alone.
 */
export function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;

  if (pathname.startsWith("/admin") && !pathname.startsWith("/admin/login")) {
    const authToken = request.cookies.get("auth_token")?.value;

    if (!authToken) {
      const loginUrl = new URL("/admin/login", request.url);
      loginUrl.searchParams.set("redirect", pathname);
      return NextResponse.redirect(loginUrl);
    }
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/admin/:path*"],
};
