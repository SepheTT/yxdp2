import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { resultExcerptMarkdown, resultTableBreaks } from "@/lib/result-markdown";

export function ResultExcerptMarkdown({ text }: { text: string }) {
  const { content, rowFragment } = resultExcerptMarkdown(text);
  return <MarkdownRenderer content={content} remarkPlugins={[resultTableBreaks]} components={{
    img: ({alt}) => <>{alt}</>,
    ...(rowFragment ? {
      // The first row is parsed as a header to recognize GFM syntax. Present all rows as excerpts.
      table: ({node: _node, children, ...props}) => <table {...props}><tbody>{children}</tbody></table>,
      thead: ({children}) => <>{children}</>,
      tbody: ({children}) => <>{children}</>,
      th: ({node: _node, children, ...props}) => <td {...props}>{children}</td>,
    } : {}),
  }} />;
}
