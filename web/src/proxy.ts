import { NextResponse, type NextRequest } from "next/server";

/**
 * Optional password gate for when the console is reachable beyond this machine (LAN or tunnel).
 * Set ACCESS_PASSWORD to enable HTTP Basic auth on every page and on the proxied /api/* routes;
 * leave it unset for local development. Requests made directly to localhost on this machine are
 * trusted; tunnels and LAN clients arrive with another hostname, so they are not.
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

function isLocal(request: NextRequest) {
  // Tunnels route by public hostname, so a request that reaches us as "localhost" came from this machine.
  const host = (request.headers.get("host") ?? "").replace(/:\d+$/, "");
  return host === "localhost" || host === "127.0.0.1" || host === "[::1]";
}

export function proxy(request: NextRequest) {
  if (!PASSWORD || isLocal(request)) return NextResponse.next();
  const header = request.headers.get("authorization") ?? "";
  if (header.startsWith("Basic ")) {
    const [user, ...rest] = atob(header.slice(6)).split(":");
    if (safeEqual(user, USER) && safeEqual(rest.join(":"), PASSWORD)) return NextResponse.next();
  }
  return new NextResponse("Authentication required", {
    status: 401,
    headers: { "WWW-Authenticate": 'Basic realm="Horizon Agent Studio", charset="UTF-8"' },
  });
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
