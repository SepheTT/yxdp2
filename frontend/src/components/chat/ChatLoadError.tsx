import Link from 'next/link';
export function ChatLoadError({message}:{message:string}) {
  return <section className="flex h-full flex-col items-center justify-center gap-4 p-8" aria-label="对话无法打开">
    <p role="alert" className="text-danger-fg">{message}</p>
    <div className="flex gap-4"><Link className="underline" href="/chat">返回任务列表</Link><Link className="underline" href="/chat">新建任务</Link></div>
  </section>;
}
