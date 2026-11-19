import ReactMarkdown from "react-markdown";

export function RecordExcerpt({ text, highlighted }: { text: string; highlighted: boolean }) {
  return <div
    data-highlighted-excerpt={highlighted || undefined}
    className={`prose prose-sm max-w-none whitespace-normal break-words dark:prose-invert prose-headings:text-sm [&_p]:whitespace-pre-wrap [&_pre]:overflow-x-auto${highlighted ? " rounded-md bg-yellow-200/30 px-3 py-2" : ""}`}
  >
    <ReactMarkdown components={{
      a: ({ children }) => <>{children}</>,
      img: ({ alt }) => <>{alt}</>,
      p: ({ children }) => <p>{highlighted ? <mark className="bg-transparent text-inherit">{children}</mark> : children}</p>,
    }}>{text}</ReactMarkdown>
  </div>;
}
