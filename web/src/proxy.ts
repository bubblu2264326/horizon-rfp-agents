import { NextResponse, type NextRequest } from "next/server";

/**
 * The console has no sign-in of its own. When the Python API requires keys (HORIZON_API_KEYS there),
 * set HORIZON_API_KEY here: it is added to proxied /api/* requests on the server side and never reaches
 * the browser.
 */
const API_KEY = process.env.HORIZON_API_KEY;

export function proxy(request: NextRequest) {
  if (!API_KEY || !request.nextUrl.pathname.startsWith("/api/")) return NextResponse.next();
  const headers = new Headers(request.headers);
  headers.set("x-api-key", API_KEY);
  return NextResponse.next({ request: { headers } });
}

export const config = {
  matcher: ["/api/:path*"],
};
