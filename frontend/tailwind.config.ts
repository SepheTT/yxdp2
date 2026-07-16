import type { Config } from "tailwindcss";

const config: Config = {
  darkMode: "class",
  content: ["./src/**/*.{ts,tsx}"],
  // preflight re-enabled — Ant Design fully removed
  theme: {
    extend: {
      colors: {
        background: "var(--background)",
        foreground: "var(--foreground)",
        card: {
          DEFAULT: "var(--card)",
          foreground: "var(--card-foreground)",
        },
        popover: {
          DEFAULT: "var(--popover)",
          foreground: "var(--popover-foreground)",
        },
        primary: {
          DEFAULT: "var(--primary)",
          foreground: "var(--primary-foreground)",
        },
        secondary: {
          DEFAULT: "var(--secondary)",
          foreground: "var(--secondary-foreground)",
        },
        muted: {
          DEFAULT: "var(--muted)",
          foreground: "var(--muted-foreground)",
        },
        accent: {
          DEFAULT: "var(--accent)",
          foreground: "var(--accent-foreground)",
        },
        destructive: {
          DEFAULT: "var(--destructive)",
        },
        border: "var(--border)",
        input: "var(--input)",
        ring: "var(--ring)",
        chart: {
          "1": "var(--chart-1)",
          "2": "var(--chart-2)",
          "3": "var(--chart-3)",
          "4": "var(--chart-4)",
          "5": "var(--chart-5)",
        },
        sidebar: {
          DEFAULT: "var(--sidebar)",
          foreground: "var(--sidebar-foreground)",
          "foreground-muted": "var(--sidebar-foreground-muted)",
          primary: "var(--sidebar-primary)",
          "primary-foreground": "var(--sidebar-primary-foreground)",
          accent: "var(--sidebar-accent)",
          "accent-foreground": "var(--sidebar-accent-foreground)",
          border: "var(--sidebar-border)",
          ring: "var(--sidebar-ring)",
        },
        success: {
          DEFAULT: "var(--success)",
          fg: "var(--success-fg)",
          bg: "var(--success-bg)",
          border: "var(--success-border)",
        },
        warning: {
          DEFAULT: "var(--warning)",
          fg: "var(--warning-fg)",
          bg: "var(--warning-bg)",
          border: "var(--warning-border)",
        },
        danger: {
          DEFAULT: "var(--danger)",
          fg: "var(--danger-fg)",
          bg: "var(--danger-bg)",
          border: "var(--danger-border)",
        },
        info: {
          DEFAULT: "var(--info)",
          fg: "var(--info-fg)",
          bg: "var(--info-bg)",
          border: "var(--info-border)",
        },
        purple: {
          DEFAULT: "var(--accent-purple)",
          fg: "var(--accent-purple-fg)",
          bg: "var(--accent-purple-bg)",
          border: "var(--accent-purple-border)",
        },
        surface: {
          DEFAULT: "var(--surface)",
          raised: "var(--surface-raised)",
          subtle: "var(--surface-subtle)",
          hover: "var(--surface-hover)",
        },
        text: {
          primary: "var(--text-primary)",
          secondary: "var(--text-secondary)",
          tertiary: "var(--text-tertiary)",
          inverse: "var(--text-inverse)",
        },
        content: {
          bg: "var(--content-bg)",
        },
      },
      boxShadow: {
        sm: "var(--shadow-sm)",
        DEFAULT: "var(--shadow)",
        lg: "var(--shadow-lg)",
      },
      borderColor: {
        faint: "var(--border-faint)",
        loud: "var(--border-loud)",
      },
      borderRadius: {
        lg: "var(--radius-lg)",    // 16px — large containers
        md: "var(--radius-md)",    // 12px — cards
        sm: "var(--radius-sm)",    // 8px — buttons, inputs
        DEFAULT: "var(--radius)",  // 12px
        "6": "6px",                // backward compat
      },
      fontSize: {
        "page-title": ["24px", { lineHeight: "1.25", fontWeight: "650", letterSpacing: "0" }],
        "section-heading": ["18px", { lineHeight: "1.35", fontWeight: "650", letterSpacing: "0" }],
        "card-title": ["15px", { lineHeight: "1.4", fontWeight: "600", letterSpacing: "0" }],
        "body": ["14px", { lineHeight: "1.55", fontWeight: "450", letterSpacing: "0" }],
        "body-lg": ["16px", { lineHeight: "1.55", fontWeight: "450", letterSpacing: "0" }],
        "body-medium": ["14px", { lineHeight: "1.55", fontWeight: "500", letterSpacing: "0" }],
        "nav": ["14px", { lineHeight: "1.3", fontWeight: "500" }],
        "caption": ["12px", { lineHeight: "1.4", fontWeight: "450", letterSpacing: "0" }],
        "caption-light": ["12px", { lineHeight: "1.4", fontWeight: "400", letterSpacing: "0" }],
        "badge": ["11px", { lineHeight: "1.3", fontWeight: "650", letterSpacing: "0" }],
      },
      fontFamily: {
        sans: [
          "var(--font-space-grotesk)",
          "-apple-system",
          "BlinkMacSystemFont",
          "PingFang SC",
          "Hiragino Sans GB",
          "Microsoft YaHei",
          "Source Han Sans SC",
          "Noto Sans SC",
          "system-ui",
          "Segoe UI",
          "Helvetica",
          "Apple Color Emoji",
          "Arial",
          "Segoe UI Emoji",
          "Segoe UI Symbol",
          "sans-serif",
        ],
        mono: ["var(--font-geist-mono)", "SF Mono", "Fira Code", "monospace"],
      },
      transitionTimingFunction: {
        "out-expo": "cubic-bezier(0.16, 1, 0.3, 1)",
      },
      keyframes: {
        "fade-in-up": {
          from: { opacity: "0", transform: "translateY(8px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
      },
      animation: {
        "fade-in-up": "fade-in-up 400ms cubic-bezier(0.16, 1, 0.3, 1)",
      },
    },
  },
  plugins: [require("@tailwindcss/typography")],
};

export default config;
