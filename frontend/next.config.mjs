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

const nextConfig = {
  // Self-contained server bundle for container deploys (see frontend/Dockerfile).
  output: "standalone",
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
    const securityHeaders = [
      { key: "X-Content-Type-Options", value: "nosniff" },
      { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
      { key: "X-DNS-Prefetch-Control", value: "on" },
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
