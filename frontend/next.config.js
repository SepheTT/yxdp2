/** @type {import('next').NextConfig} */
const apiProxyTarget = process.env.API_PROXY_TARGET?.replace(/\/$/, "");
const basePath = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
const path = require("node:path");

const nextConfig = {
  reactStrictMode: true,
  swcMinify: false,
  distDir: process.env.NEXT_DIST_DIR || ".next",
  ...(basePath ? { basePath } : {}),
  webpack(config) {
    config.resolve = config.resolve || {};
    config.resolve.alias = config.resolve.alias || {};
    // pdfjs-dist 5.x default entry can crash under Next's browser bundling;
    // force React-PDF to use the legacy-compatible main bundle instead.
    config.resolve.alias["pdfjs-dist$"] = path.resolve(
      __dirname,
      "node_modules/pdfjs-dist/legacy/build/pdf.mjs",
    );
    return config;
  },
  async rewrites() {
    if (!apiProxyTarget) {
      return [];
    }

    return [
      {
        source: "/api/v1/:path*",
        destination: `${apiProxyTarget}/api/v1/:path*`,
      },
    ];
  },
};

module.exports = nextConfig;
