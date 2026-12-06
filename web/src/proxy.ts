import { NextResponse, type NextRequest } from "next/server";

/**
 * Optional password gate for when the console is reachable beyond this machine (LAN or tunnel).
 * Set ACCESS_PASSWORD to enable HTTP Basic auth on every page and on the proxied /api/* routes;
 * leave it unset for local development. Requests made directly to localhost on this machine are
 * trusted in development (see TRUST_LOCALHOST); tunnels and LAN clients arrive with another hostname, so they are not.
 * /healthz is never gated, so container probes work without credentials.
 * Browsers cache the credentials per origin, so the EventSource run stream is covered too.
 */
const PASSWORD = process.env.ACCESS_PASSWORD;
const USER = process.env.ACCESS_USER ?? "horizon";

function safeEqual(a: string, b: string) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

/**
 * Whether "the request came from this machine" may skip the password.
 *
 * - ACCESS_TRUST_LOCALHOST=1: always trust localhost (e.g. behind a sidecar that terminates auth).
 * - ACCESS_TRUST_LOCALHOST=0: never trust it.
 * - unset: trust it in development only. In production (NODE_ENV=production) the Host header is whatever an
 *   upstream proxy or the client sends, so "localhost" proves nothing and the password always applies.
 */
const TRUST_LOCALHOST =
  process.env.ACCESS_TRUST_LOCALHOST === "1" ||
  (process.env.ACCESS_TRUST_LOCALHOST !== "0" && process.env.NODE_ENV !== "production");

function isLocal(request: NextRequest) {
  if (!TRUST_LOCALHOST) return false;
  // Tunnels route by public hostname, so a request that reaches us as "localhost" came from this machine.
  const host = (request.headers.get("host") ?? "").replace(/:\d+$/, "");
  return host === "localhost" || host === "127.0.0.1" || host === "[::1]";
}

/**
 * When the Python API requires keys (HORIZON_API_KEYS there), set HORIZON_API_KEY here: it is added to
 * proxied /api/* requests on the server side and never reaches the browser.
 */
const API_KEY = process.env.HORIZON_API_KEY;

function pass(request: NextRequest) {
  if (!API_KEY || !request.nextUrl.pathname.startsWith("/api/")) return NextResponse.next();
  const headers = new Headers(request.headers);
  headers.set("x-api-key", API_KEY);
  return NextResponse.next({ request: { headers } });
}

export function proxy(request: NextRequest) {
  if (!PASSWORD || isLocal(request)) return pass(request);
  const header = request.headers.get("authorization") ?? "";
  if (header.startsWith("Basic ")) {
    const [user, ...rest] = atob(header.slice(6)).split(":");
    if (safeEqual(user, USER) && safeEqual(rest.join(":"), PASSWORD)) return pass(request);
  }
  return new NextResponse("Authentication required", {
    status: 401,
    headers: { "WWW-Authenticate": 'Basic realm="Horizon Agent Studio", charset="UTF-8"' },
  });
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|healthz$).*)"],
};
