/** @type {import('next').NextConfig} */
const apiProxyTarget = process.env.API_PROXY_TARGET?.replace(/\/$/, "");
const basePath = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
const path = require("node:path");

const nextConfig = {
  reactStrictMode: true,
  swcMinify: false,
  distDir: process.env.NEXT_DIST_DIR || ".next",
  output: "standalone",
  ...(basePath ? { basePath } : {}),
  webpack(config, { webpack } = {}) {
    config.resolve = config.resolve || {};
    config.resolve.alias = config.resolve.alias || {};
    // FileX falls back when optional viewers are unavailable.
    // Next 总会传入 webpack；单独调用（如 pdfjs-build-alignment 测试）时跳过。
    if (webpack) {
      config.plugins = config.plugins || [];
      config.plugins.push(new webpack.IgnorePlugin({
        resourceRegExp: /^(?:monaco-editor|@google\/model-viewer|epubjs|mermaid)$/,
        contextRegExp: /[\\/]node_modules[\\/]@brftech[\\/]filex[\\/]dist(?:[\\/]|$)/,
      }));
    }
    // Pin React-PDF to pdfjs-dist's *minified* ESM build.
    //
    // Every unminified pdfjs-dist build (`build/pdf.mjs` and `legacy/build/pdf.mjs`
    // alike) is itself a webpack bundle, and declares `var __webpack_exports__ = {}`
    // at top level. Webpack wraps each module as
    //   function (module, __webpack_exports__, __webpack_require__) { ... }
    // and in development the body runs inside a strict-mode direct `eval`, so that
    // `var` hoists a *new*, still-undefined `__webpack_exports__` over the wrapper's
    // parameter. Webpack's own harmony header is the first statement to run:
    //   __webpack_require__.r(__webpack_exports__)   // -> Object.defineProperty(undefined, …)
    // which throws `TypeError: Object.defineProperty called on non-object` from
    // inside pdf.mjs before React-PDF ever loads a document. (Webpack renames the
    // nested `__webpack_require__` for us — see `__nested_webpack_require_*` in the
    // emitted chunk — but it does not rename `__webpack_exports__`.)
    //
    // Minification renames those locals away, so `build/pdf.min.mjs` contains no
    // `__webpack_exports__`/`__webpack_require__` to shadow anything. Same exports,
    // same version, and it pairs with the `build/pdf.worker.min.mjs` that
    // `scripts/copy-pdf-worker.mjs` copies.
    //
    // `src/lib/pdfjs-build-alignment.test.ts` fails if this drifts back.
    config.resolve.alias["pdfjs-dist$"] = path.resolve(
      __dirname,
      "node_modules/pdfjs-dist/build/pdf.min.mjs",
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

// 院内：内部版本号（见 build-version.js）；拿不到时为空串，页面不显示。
nextConfig.env = { ...(nextConfig.env || {}), NEXT_PUBLIC_BUILD_VERSION: require("./build-version").buildVersion() };

module.exports = nextConfig;
