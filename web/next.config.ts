import type { NextConfig } from "next";

const API_ORIGIN = process.env.API_ORIGIN ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  // Self-contained server (server.js + traced node_modules) for the container image; see web/Dockerfile.
  // Note: rewrites are resolved at build time, so API_ORIGIN must be set when `next build` runs.
  output: "standalone",
  // The browser only ever talks to this server; /api/* is proxied to the Python service, which can
  // stay bound to localhost. This makes the console usable from other devices on the network.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_ORIGIN}/api/:path*` }];
  },
  // The dev-mode Next.js badge sits bottom-right, clear of the sidebar footer.
  devIndicators: { position: "bottom-right" },
  // Gzip buffers server-sent events; the run timeline must stream.
  compress: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
