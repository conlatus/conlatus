import path from "node:path";
import { fileURLToPath } from "node:url";

/** @type {import('next').NextConfig} */
const isDev = process.env.NODE_ENV !== "production";
const apiUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const apiOrigin = (() => {
  try {
    return new URL(apiUrl).origin;
  } catch {
    return "http://localhost:8000";
  }
})();

// Extra origins permitted to load dev assets. Next.js 16 blocks cross-origin
// requests to /_next/* unless the origin is listed here, which breaks hosted
// previews (e.g. an *.e2b.app proxy or any Codespaces/tunnel domain) by serving
// HTML without CSS/JS. Production builds are unaffected by this option.
const devOrigins = (
  process.env.ALLOWED_DEV_ORIGINS ||
  // Local preview proxies and hosted dev domains.
  "*.e2b.app,*.e2b.dev,*.vercel.app,*.ngrok-free.app,*.ngrok.io,*.trycloudflare.com,*.loca.lt,*.gitpod.io,*.app.github.dev"
)
  .split(",")
  .map((origin) => origin.trim())
  .filter(Boolean);

const projectDir = path.dirname(fileURLToPath(import.meta.url));
// npm workspaces hoist dependencies to the repository root, so Turbopack must
// treat that directory (not frontend/) as the workspace root.
const workspaceRoot = path.resolve(projectDir, "..");

const nextConfig = {
  // Self-contained server bundle for container deploys (see frontend/Dockerfile).
  output: "standalone",

  // Bind the bundler to the monorepo root so hoisted node_modules resolve and
  // the "multiple lockfiles" warning goes away.
  turbopack: { root: workspaceRoot },

  // Development-only: allow the sandbox/preview proxy origins to fetch assets.
  allowedDevOrigins: devOrigins,
  poweredByHeader: false,
  reactStrictMode: true,

  // Smaller client payloads from barrel-file icon/shader packages.
  experimental: {
    optimizePackageImports: ["@phosphor-icons/react", "lucide-react", "framer-motion"],
  },

  compiler: {
    // Strip console.* from production bundles except warnings/errors.
    removeConsole: isDev ? false : { exclude: ["error", "warn"] },
  },

  // Self-hosted fonts + MediaPipe/model assets must be included in the
  // standalone server trace.
  outputFileTracingIncludes: {
    "/**": ["./node_modules/geist/dist/**/*"],
  },

  images: {
    formats: ["image/avif", "image/webp"],
    remotePatterns: [
      { protocol: "https", hostname: "**.googleusercontent.com" },
      { protocol: "https", hostname: "**.firebasestorage.app" },
      { protocol: "https", hostname: "storage.googleapis.com" },
    ],
  },

  // Proxy API calls through the web origin so the browser never talks to a
  // hard-coded localhost URL and cookies stay first-party.
  async rewrites() {
    return [
      // Bare proxy path (no trailing slash) maps to the API root.
      {
        source: "/api/backend",
        destination: apiOrigin,
      },
      {
        source: "/api/backend/:path*",
        destination: `${apiOrigin}/:path*`,
      },
    ];
  },

  async headers() {
    // MediaPipe (WebAssembly) needs 'wasm-unsafe-eval'; the dev server also needs
    // 'unsafe-eval' for its hot-reload runtime.
    const scriptSrc = isDev ? "'self' 'unsafe-inline' 'unsafe-eval'" : "'self' 'unsafe-inline' 'wasm-unsafe-eval'";

    // Deliberately permissive for connect-src/media-src because candidates may
    // be served from a proxy domain and the app connects to a separately hosted
    // API. Objects and framing stay locked down.
    const contentSecurityPolicy = [
      "default-src 'self'",
      `script-src ${scriptSrc}`,
      "style-src 'self' 'unsafe-inline'",
      "img-src 'self' data: blob: https:",
      "font-src 'self' data:",
      "media-src 'self' blob: data:",
      "connect-src 'self' https: wss: http://localhost:* ws://localhost:*",
      "worker-src 'self' blob:",
      "object-src 'none'",
      "base-uri 'self'",
      "form-action 'self'",
    ]
      // Never let a third-party page frame the admin dashboard / recruitment app.
      .concat(isDev ? [] : ["frame-ancestors 'none'"])
      .join("; ");

    const securityHeaders = [
      { key: "X-Content-Type-Options", value: "nosniff" },
      { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
      { key: "X-DNS-Prefetch-Control", value: "on" },
      {
        key: "Permissions-Policy",
        value: "camera=(self), microphone=(self), geolocation=()",
      },
      { key: "Content-Security-Policy", value: contentSecurityPolicy },
      ...(isDev ? [] : [{ key: "X-Frame-Options", value: "DENY" }]),
      ...(isDev
        ? []
        : [
            {
              key: "Strict-Transport-Security",
              value: "max-age=31536000; includeSubDomains",
            },
          ]),
    ];

    return [
      {
        // MediaPipe WASM + face landmark model are content-addressed and safe to
        // cache aggressively; they are the largest assets in the app (~45 MB).
        source: "/mediapipe/:path*",
        headers: [
          { key: "Cache-Control", value: "public, max-age=31536000, immutable" },
          ...securityHeaders,
        ],
      },
      {
        source: "/(.*)",
        headers: securityHeaders,
      },
    ];
  },

  async redirects() {
    return [
      { source: "/login", destination: "/admin/login", permanent: false },
      { source: "/signup", destination: "/admin/login?tab=register", permanent: false },
      { source: "/register", destination: "/admin/login?tab=register", permanent: false },
    ];
  },
};

export default nextConfig;
