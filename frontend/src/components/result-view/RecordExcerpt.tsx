import ReactMarkdown from "react-markdown";

function RecordFields({ text }: { text: string }) {
  const [heading, ...lines] = text.split(/\r?\n/);
  const fields = lines.filter(line => line.trim());
  if (!/^# \S/.test(heading) || !fields.length || !fields.every(line => /^- [^:：\s][^:：]*[:：][ \t]*\S/.test(line))) {
    return <p>{text}</p>;
  }
  return <>
    <h5 className="whitespace-pre-wrap">{heading.slice(2)}</h5>
    <ul className="whitespace-pre-wrap">{fields.map((line, index) => <li key={index}>{line.slice(2)}</li>)}</ul>
  </>;
}

export function RecordExcerpt({ text, highlighted, format = 'markdown' }: {
  text: string; highlighted: boolean; format?: 'markdown' | 'record-fields';
}) {
  return <div
    data-highlighted-excerpt={highlighted || undefined}
    className={`prose prose-sm max-w-none whitespace-normal break-words dark:prose-invert prose-headings:text-sm [&_p]:whitespace-pre-wrap [&_pre]:overflow-x-auto${highlighted ? " rounded-md bg-yellow-200/30 px-3 py-2" : ""}`}
  >
    {format === 'record-fields' ? <RecordFields text={text}/> : <ReactMarkdown components={{
      a: ({ children }) => <>{children}</>,
      img: ({ alt }) => <>{alt}</>,
      p: ({ children }) => <p>{highlighted ? <mark className="bg-transparent text-inherit">{children}</mark> : children}</p>,
    }}>{text}</ReactMarkdown>}
  </div>;
}
