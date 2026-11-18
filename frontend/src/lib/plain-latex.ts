// Recognition output and model answers sometimes carry inline LaTeX
// ("2400\mu \mathrm{g}", "38.5 ^ {\circ} \mathrm{C}", "$8.5 \times 3$").
// Chat does not render math, so readers saw the raw commands. Only known
// commands are rewritten; unknown backslash text is left as written.

const SYMBOLS: Record<string, string> = {
  mu: "μ", alpha: "α", beta: "β", gamma: "γ", delta: "δ", Delta: "Δ", kappa: "κ",
  lambda: "λ", pi: "π", sigma: "σ", times: "×", div: "÷", cdot: "·", pm: "±",
  le: "≤", leq: "≤", ge: "≥", geq: "≥", ne: "≠", neq: "≠", approx: "≈", sim: "~",
  circ: "°", degree: "°", rightarrow: "→", to: "→", leftarrow: "←", infty: "∞", "%": "%",
};
const SUPERSCRIPT: Record<string, string> = {
  "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹",
  "+": "⁺", "-": "⁻", "−": "⁻",
};
const SUBSCRIPT: Record<string, string> = {
  "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄", "5": "₅", "6": "₆", "7": "₇", "8": "₈", "9": "₉",
  "+": "₊", "-": "₋",
};
const WRAPPERS = /\\(?:mathrm|text|mathbf|textbf|mathit|operatorname|rm)\s*\{([^{}]*)\}/g;
const SYMBOLIC_SUBSCRIPT = /\$([A-Za-z][A-Za-z0-9]{0,7}_(?:\{(?:[A-Za-z0-9~ ]|\\sim){1,24}\}|[A-Za-z0-9~]{1,16})(?:\/[A-Za-z][A-Za-z0-9]{0,7})?)\$/g;

function script(body: string, table: Record<string, string>, marker: string): string {
  const value = body.trim();
  if (value === "°" || value === "\\circ") return "°";
  return [...value].every((ch) => ch in table) ? [...value].map((ch) => table[ch]).join("") : marker + value;
}

function convert(text: string): string {
  let out = text;
  for (let i = 0; i < 3; i += 1) out = out.replace(WRAPPERS, "$1");
  // "\mu g" is one unit (μg); operators keep the writer's spacing.
  out = out.replace(/\\(mu|alpha|beta|gamma|kappa)(?![A-Za-z]) ?(?=[A-Za-z])/g, (_m, name: string) => SYMBOLS[name]);
  out = out.replace(/\\([A-Za-z]+|%)(?![A-Za-z])/g, (match, name: string) => SYMBOLS[name] ?? match);
  out = out.replace(/\s*\^\s*\{([^{}]*)\}|\^([0-9])/g, (_m, body?: string, digit?: string) =>
    script(body ?? digit ?? "", SUPERSCRIPT, "^"));
  out = out.replace(/_\{([^{}]*)\}/g, (_m, body: string) => script(body, SUBSCRIPT, "_"));
  return out.replace(/\\[,;: ]/g, " ");
}

export function plainLatex(text: string): string {
  if (!text || (!text.includes("\\") && !text.includes("^") && !text.includes("_{") && !text.includes("$"))) return text;
  // Unwrap explicit subscripts first so an earlier price does not consume the
  // opening dollar of a formula when the general pattern pairs delimiters.
  const symbols = text.replace(SYMBOLIC_SUBSCRIPT, (_match, body: string) => convert(body));
  // $...$ spans that hold a command or are a bare formula are math, not
  // currency ("$5 和 $6" keeps its dollars).
  const unwrapped = symbols.replace(/\$([^$\n]{1,300}?)\$/g, (match, body: string) =>
    /\\[A-Za-z%]/.test(body) || (/^[\d\s.,+\-*/=()%^_{}×÷·]+$/.test(body) && /\d/.test(body)
      && /[\^_%=×÷*+]/.test(body) && !/^\s*[+\-*/=×÷·]|[+\-*/=×÷·]\s*$/.test(body))
      ? convert(body) : match);
  return convert(unwrapped);
}

type TextNode = { type: string; value?: string; children?: TextNode[] };

/** remark plugin: rewrite plain text nodes only; code and inline code stay verbatim. */
export function remarkPlainLatex() {
  const visit = (node: TextNode) => {
    if (node.type === "text" && typeof node.value === "string") node.value = plainLatex(node.value);
    if (node.type === "code" || node.type === "inlineCode") return;
    node.children?.forEach(visit);
  };
  return (tree: TextNode) => visit(tree);
}
