import type { Config } from "tailwindcss";

const config: Config = {
  darkMode: "class",          // Only activate dark mode via explicit `class="dark"` on <html>, never auto-detect
  content: ["./src/**/*.{ts,tsx}"],
  corePlugins: {
    preflight: false, // Disable Tailwind base reset — prevents breaking Ant Design
  },
  theme: {
    extend: {
      colors: {
        accent: {
          DEFAULT: "#ae5630",
          light: "rgba(174, 86, 48, 0.08)",
          hover: "rgba(174, 86, 48, 0.14)",
        },
        success: {
          DEFAULT: "#3d7a3d",
          light: "rgba(61, 122, 61, 0.08)",
        },
        warning: {
          DEFAULT: "#c4841d",
          light: "rgba(196, 132, 29, 0.08)",
        },
        danger: {
          DEFAULT: "#c0392b",
          light: "rgba(192, 57, 43, 0.08)",
        },
        sidebar: {
          bg: "#F5F5F0",
          hover: "rgba(174, 86, 48, 0.08)",
          active: "rgba(174, 86, 48, 0.14)",
          text: "#6b6b65",
          "text-active": "#1a1a18",
          border: "rgba(0, 0, 0, 0.08)",
        },
        surface: {
          DEFAULT: "#ffffff",
          hover: "rgba(0, 0, 0, 0.04)",
        },
        content: {
          bg: "#F5F5F0",
        },
      },
      fontFamily: {
        sans: ["Inter", "Noto Sans SC", "system-ui", "sans-serif"],
        serif: ["Noto Serif SC", "Georgia", "serif"],
      },
    },
  },
  plugins: [require("@tailwindcss/typography")],
};

export default config;
