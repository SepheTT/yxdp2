import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { contractRoot } from "../contracts.js";
// Use exactly the next request contract's per-text Unicode character limit.
export const MODEL_TOOL_RESULT_MAX_CHARS = JSON.parse(readFileSync(resolve(contractRoot, "model-gateway-request.schema.json"), "utf8")).$defs.textContent.properties.text.maxLength;
function unicodeChars(text) {
    let count = 0;
    for (const _ of text)
        count++;
    return count;
}
/** Bound only the final model view; canonical tool receipts stay intact. */
export function limitModelToolResults(payload) {
    const request = payload;
    const messages = request.context?.messages;
    if (!Array.isArray(messages))
        return payload;
    let changed = false;
    const bounded = messages.map(message => {
        if (message.role !== "toolResult" || !Array.isArray(message.content))
            return message;
        const texts = message.content.flatMap(item => typeof item === "object" && item !== null && !Array.isArray(item)
            && item.type === "text" && typeof item.text === "string" ? [item.text] : []);
        if (!texts.some(text => text.length > MODEL_TOOL_RESULT_MAX_CHARS
            && unicodeChars(text) > MODEL_TOOL_RESULT_MAX_CHARS))
            return message;
        const chars = texts.reduce((total, text) => total + unicodeChars(text), 0);
        changed = true;
        return { ...message, content: [{ type: "text", text: JSON.stringify({
                        ok: false, error: "tool_result_too_large", original_chars: chars, max_chars: MODEL_TOOL_RESULT_MAX_CHARS,
                        instruction: "本次工具结果过大，正文未交给模型，也不能作为证据引用。请缩小查询范围、降低工具已有的 max_chars/limit/page_size，或使用先前签发的续读游标分段读取；不要原样重复调用。若工具已执行写入，不要重复写入，请用只读工具核实结果。若无法缩小，请向用户说明并请求更具体的范围。",
                    }) }] };
    });
    return changed ? { ...payload, context: { ...request.context, messages: bounded } } : payload;
}
//# sourceMappingURL=tool-result-limit.js.map