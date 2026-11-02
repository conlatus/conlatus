import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootEnvPath = path.resolve(__dirname, "../.env");

// Parse root .env so client components receive accurate environment variables
const parsedEnv = {};
if (fs.existsSync(rootEnvPath)) {
  const fileContent = fs.readFileSync(rootEnvPath, "utf-8");
  for (const line of fileContent.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (trimmed && !trimmed.startsWith("#") && trimmed.includes("=")) {
      const idx = trimmed.indexOf("=");
      const key = trimmed.slice(0, idx).trim();
      let val = trimmed.slice(idx + 1).trim();
      // Strip surrounding quotes if present
      if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
        val = val.slice(1, -1);
      }
      parsedEnv[key] = val;
    }
  }
}

/** @type {import('next').NextConfig} */
const nextConfig = {
  env: {
    NEXT_PUBLIC_API_URL: parsedEnv.NEXT_PUBLIC_API_URL || process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000",
    NEXT_PUBLIC_BYPASS_SEB_CHECK: parsedEnv.NEXT_PUBLIC_BYPASS_SEB_CHECK ?? process.env.NEXT_PUBLIC_BYPASS_SEB_CHECK ?? "false",
    NEXT_PUBLIC_SEB_CONFIG_HOST: parsedEnv.NEXT_PUBLIC_SEB_CONFIG_HOST || process.env.NEXT_PUBLIC_SEB_CONFIG_HOST || "localhost:8000",
  },
  async redirects() {
    return [
      {
        source: "/login",
        destination: "/admin/login",
        permanent: false,
      },
      {
        source: "/signup",
        destination: "/admin/login?tab=register",
        permanent: false,
      },
      {
        source: "/register",
        destination: "/admin/login?tab=register",
        permanent: false,
      },
    ];
  },
};

export default nextConfig;
