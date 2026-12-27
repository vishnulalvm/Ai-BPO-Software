import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

/**
 * Text an agent or a person wrote, shown with its formatting.
 *
 * Only what an answer in a chat needs gets through: paragraphs, emphasis, lists, code, quotes and links.
 * HTML in the text is never rendered. An image is left out (showing it would fetch an address the text
 * chose), and a heading is shown as a line in bold. In a `document`, which has parts, headings look like them,
 * and tables are drawn.
 */
const ALLOWED = ["p", "br", "strong", "em", "ul", "ol", "li", "code", "pre", "blockquote", "a", "hr", "h1", "h2", "h3", "h4", "h5", "h6"];
const IN_A_DOCUMENT = [...ALLOWED, "table", "thead", "tbody", "tr", "th", "td", "del"];

const Heading: Components["h1"] = ({ children }) => <p className="font-semibold">{children}</p>;

const COMPONENTS: Components = {
  // Links leave the app, and the page they open learns nothing about this one.
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noreferrer noopener">
      {children}
    </a>
  ),
  h1: Heading,
  h2: Heading,
  h3: Heading,
  h4: Heading,
  h5: Heading,
  h6: Heading,
};

/** Under the title of the dialog or the page that shows the document, whatever level the text gives them. */
const DOCUMENT: Components = {
  ...COMPONENTS,
  h1: ({ children }) => <h3 className="pt-1 text-title">{children}</h3>,
  h2: ({ children }) => <h4 className="pt-3 text-heading">{children}</h4>,
  h3: ({ children }) => <h5 className="pt-2 text-label">{children}</h5>,
  // A wide one scrolls by itself, so the text around it keeps its width.
  table: ({ children }) => (
    <div className="plain-scroll overflow-x-auto">
      <table className="border-collapse text-start">{children}</table>
    </div>
  ),
};

const STYLE = [
  "space-y-2 text-[0.9375rem] break-words text-ink",
  "[&_ul]:list-disc [&_ul]:space-y-1 [&_ul]:ps-5 [&_ol]:list-decimal [&_ol]:space-y-1 [&_ol]:ps-5",
  "[&_a]:text-accent [&_a]:underline [&_a]:underline-offset-2",
  "[&_code]:rounded [&_code]:bg-paper-2 [&_code]:px-1 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-[0.875em]",
  "[&_pre]:overflow-x-auto [&_pre]:rounded-lg [&_pre]:bg-paper-2 [&_pre]:p-3 [&_pre_code]:bg-transparent [&_pre_code]:p-0",
  "[&_blockquote]:border-s-2 [&_blockquote]:border-line-2 [&_blockquote]:ps-3 [&_blockquote]:text-ink-2",
  "[&_hr]:border-line",
  "[&_td]:border [&_td]:border-line [&_td]:px-2.5 [&_td]:py-1 [&_th]:border [&_th]:border-line [&_th]:px-2.5 [&_th]:py-1 [&_th]:text-label",
].join(" ");

export function Markdown({ text, document = false }: { text: string; document?: boolean }) {
  return (
    <div className={STYLE}>
      <ReactMarkdown
        allowedElements={document ? IN_A_DOCUMENT : ALLOWED}
        unwrapDisallowed
        skipHtml
        remarkPlugins={document ? [remarkGfm] : []}
        components={document ? DOCUMENT : COMPONENTS}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
