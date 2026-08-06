import type { ProductTypeOption } from "@/components/skill-studio/ProductTypeSelector";

type ConversationMessage = {
  role: string;
  content?: unknown;
  parts?: Array<{ type?: unknown; text?: unknown }>;
};

function messageTextForSolidify(message: ConversationMessage): string {
  const parts: string[] = [];
  if (typeof message.content === "string" && message.content.trim()) parts.push(message.content.trim());
  for (const part of message.parts ?? []) {
    if (part.type === "text" && typeof part.text === "string" && part.text.trim()) parts.push(part.text.trim());
  }
  return Array.from(new Set(parts)).join("\n").trim();
}

export function buildSolidifyDraftText(messages: ConversationMessage[], input: string): string {
  const lines = messages.flatMap((message) => {
    const text = messageTextForSolidify(message);
    return text ? [`${message.role === "assistant" ? "助手" : "用户"}：${text}`] : [];
  });
  if (input.trim()) lines.push(`用户：${input.trim()}`);
  return lines.join("\n\n").slice(0, 12000);
}

export type ClinicalProductCreation =
  | { owner: "product_registry"; payload: { intent: string; hint: { product_id: string }; confirmation_answers: ProductTypeOption["confirmationAnswers"] } }
  | { owner: "decision_tree"; payload: { template_id: string | undefined; name: string; description: string } }
  | { owner: "weighted_scoring"; payload: { template_id: string | undefined; name: string; description: string } }
  | { owner: "blueprint"; payload: { target_artifact_kind: string; name: string; description: string; template_parameters: ProductTypeOption["templateParameters"] } };

export function buildClinicalProductCreation(option: ProductTypeOption): ClinicalProductCreation {
  if (option.productId) {
    return {
      owner: "product_registry",
      payload: {
        intent: option.title,
        hint: { product_id: option.productId },
        confirmation_answers: option.confirmationAnswers,
      },
    };
  }
  if (option.archetype === "decision_tree") {
    return { owner: "decision_tree", payload: { template_id: option.templateId, name: option.title, description: option.description } };
  }
  if (option.archetype === "weighted_scoring") {
    return { owner: "weighted_scoring", payload: { template_id: option.templateId, name: option.title, description: option.description } };
  }
  return {
    owner: "blueprint",
    payload: {
      target_artifact_kind: option.artifactKind,
      name: option.title,
      description: option.description,
      template_parameters: option.templateParameters,
    },
  };
}

export function buildClinicalChatDraftCreation(
  option: ProductTypeOption,
  messages: ConversationMessage[],
  input: string,
) {
  return {
    target_artifact_kind: option.artifactKind,
    conversation_text: buildSolidifyDraftText(messages, input),
    template_parameters: option.templateParameters,
  };
}
