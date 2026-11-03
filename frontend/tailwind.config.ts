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

        /* ── UI v2 新设计令牌（平行层，全部新 key，不改上面任何一个）──
           存在意义：老 token 一旦改值就是全站 73 个页面同时换脸；新 token 是"只定义、
           不应用"，谁引用谁才变，可以一页一页迁移。取值见 src/app/ui-tokens.css */
        ui: {
          canvas: "var(--ui-canvas)",
          "canvas-soft": "var(--ui-canvas-soft)",
          surface: "var(--ui-surface)",
          "surface-solid": "var(--ui-surface-solid)",
          "surface-quiet": "var(--ui-surface-quiet)",
          ink: "var(--ui-ink)",
          "ink-soft": "var(--ui-ink-soft)",
          "ink-muted": "var(--ui-ink-muted)",
          "ink-body": "var(--ui-ink-body)",
          "ink-faint": "var(--ui-ink-faint)",
          "ink-inverse": "var(--ui-ink-inverse)",
          brand: "var(--ui-brand)",
          "brand-solid": "var(--ui-brand-solid)",
          "brand-violet": "var(--ui-brand-violet)",
          line: "var(--ui-line)",
          "line-strong": "var(--ui-line-strong)",
          "line-faint": "var(--ui-line-faint)",
          hover: "var(--ui-hover-bg)",
          tone: {
            "blue-bg": "var(--ui-tone-blue-bg)",
            "blue-fg": "var(--ui-tone-blue-fg)",
            "red-bg": "var(--ui-tone-red-bg)",
            "red-fg": "var(--ui-tone-red-fg)",
            "orange-bg": "var(--ui-tone-orange-bg)",
            "orange-fg": "var(--ui-tone-orange-fg)",
          },
        },
      },
      boxShadow: {
        sm: "var(--shadow-sm)",
        DEFAULT: "var(--shadow)",
        lg: "var(--shadow-lg)",
        // UI v2 新阴影（新 key，不动上面那套）
        "ui-card": "var(--ui-shadow-card)",
        "ui-composer": "var(--ui-shadow-composer)",
        "ui-sidebar": "var(--ui-shadow-sidebar)",
        "ui-brand": "var(--ui-shadow-brand)",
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
        // UI v2 新圆角（新 key，不动上面那套）
        "ui-xs": "var(--ui-radius-xs)",
        "ui-sm": "var(--ui-radius-sm)",
        "ui-md": "var(--ui-radius-md)",
        "ui-lg": "var(--ui-radius-lg)",
        "ui-xl": "var(--ui-radius-xl)",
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
        /* ── UI v2 新字号档（新 key，不动上面那套）────────────────────
           取自 /portal 基线：新设计更重（780/750/650/550），字号也更大一档 */
        "ui-hero": ["41px", { lineHeight: "1.2", fontWeight: "780", letterSpacing: "-1px" }],
        "ui-hero-sub": ["17px", { lineHeight: "1.5", fontWeight: "450", letterSpacing: "0.2px" }],
        "ui-nav": ["14px", { lineHeight: "1.3", fontWeight: "550", letterSpacing: "0" }],
        "ui-card-title": ["13px", { lineHeight: "1.35", fontWeight: "750", letterSpacing: "0" }],
        "ui-caption": ["12px", { lineHeight: "1.3", fontWeight: "450", letterSpacing: "0" }],
        "ui-chip": ["12px", { lineHeight: "1.3", fontWeight: "650", letterSpacing: "0" }],
        "ui-body": ["16px", { lineHeight: "1.7", fontWeight: "450", letterSpacing: "0" }],
      },
      fontFamily: {
        /* 与 clinical.css 的 --font-sans 同一套医院终端字体栈 */
        sans: [
          "Segoe UI",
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
        // 假流式：每新出一块正文淡入（用户口径"渐隐式、一行一行出来"）。
        // 刻意不加 fill-mode both —— 万一动画没跑（reduced-motion / CSS 未加载），
        // 文字必须仍然可见，而不是停在 opacity:0。
        "reveal-line": {
          from: { opacity: "0", transform: "translateY(3px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
      },
      animation: {
        "fade-in-up": "fade-in-up 400ms cubic-bezier(0.16, 1, 0.3, 1)",
        "reveal-line": "reveal-line 240ms cubic-bezier(0.16, 1, 0.3, 1)",
      },
    },
  },
  plugins: [require("@tailwindcss/typography")],
};

export default config;
