"use client"

import { useTheme } from 'next-themes'
import { Toaster as Sonner, ToasterProps } from 'sonner'

export function Toaster({ ...props }: ToasterProps) {
  const { forcedTheme, resolvedTheme } = useTheme()
  const theme = forcedTheme ?? resolvedTheme

  return (
    <Sonner
      theme={theme === 'dark' ? 'dark' : 'light'}
      className='toaster group [&_div[data-content]]:w-full'
      style={
        {
          '--normal-bg': 'var(--popover)',
          '--normal-text': 'var(--popover-foreground)',
          '--normal-border': 'var(--border)',
          /* 用户口径（2026-09-30）："你的提示弹窗太丑了，也没有背景，和底下的文字混在一起，
             根本看不清"。
             根因：原来这四行写的是 `--info-bg: var(--info-bg)` 这种**自引用** —— 同一元素上
             自定义属性引用自己，CSS 判定为 guaranteed-invalid，于是 sonner 的
             `background: var(--info-bg)` 整条失效。实测 info toast 计算值
             `background-color: rgba(0, 0, 0, 0)`（全透明），只剩 1px 彩边和投影，
             文字直接压在页面内容上。（`--normal-bg: var(--popover)` 与
             `--error-bg: var(--danger-bg)` 不是自引用，但它们指向的 token 本身只有 8~10% alpha，
             richColors 拿它当底色一样很淡。）
             现在四个底色直接给**不透明实色** = 同一批语义色叠在白底上（info 13% / success 13% /
             warning 13% / danger 12%）。 */
          /* 描边同理：`--info-border: var(--info-border)` 也是自引用 —— 失效后
             `border-color` 退化成 currentColor，实测 info toast 的边线是**实心蓝**
             rgb(37,99,235)，比该有的 20% 语义边重得多。这里直接写 rgba。 */
          '--success-bg': '#E0F6F3',
          '--success-text': 'var(--success-fg)',
          '--success-border': 'rgba(20, 184, 166, 0.3)',
          '--warning-bg': '#FEF2DF',
          '--warning-text': 'var(--warning-fg)',
          '--warning-border': 'rgba(245, 158, 11, 0.32)',
          '--error-bg': '#FDE9E9',
          '--error-text': 'var(--danger-fg)',
          '--error-border': 'rgba(239, 68, 68, 0.3)',
          '--info-bg': '#E6EFFE',
          '--info-text': 'var(--info-fg)',
          '--info-border': 'rgba(59, 130, 246, 0.28)',
        } as React.CSSProperties
      }
      {...props}
    />
  )
}
