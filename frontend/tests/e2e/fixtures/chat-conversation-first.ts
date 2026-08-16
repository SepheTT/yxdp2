import type { Page, Route } from "@playwright/test";

export type ChatConversationScenario =
  | "plain"
  | "selection"
  | "running-result"
  | "multi-artifact"
  | "grounded"
  | "partial"
  | "failure";

export type ChatAccessRole = "admin" | "member" | "viewer";

export type ChatFixtureDiagnostics = {
  submittedMessages: Array<Record<string, unknown>>;
  unexpectedApiRequests: string[];
};

type MockOptions = {
  apiBaseUrl: string;
  baseUrl: string;
  role?: ChatAccessRole;
  accessProfile?: "standard" | "chat_first";
  runtimeKind?: "legacy" | "pi_v1";
};

const scenarioTitles: Record<ChatConversationScenario, string> = {
  plain: "普通回答",
  selection: "能力选择",
  "running-result": "运行结果",
  "multi-artifact": "演示文稿交付",
  grounded: "资料问答",
  partial: "部分可用结果",
  failure: "失败处理",
};

function corsHeaders(baseUrl: string) {
  return {
    "Access-Control-Allow-Origin": baseUrl,
    "Access-Control-Allow-Headers": "Authorization, Content-Type, X-User-Id",
    "Access-Control-Allow-Methods": "GET,POST,PATCH,DELETE,OPTIONS",
  };
}

function envelope<T>(data: T) {
  return { success: true, data, error: null };
}

async function json(route: Route, payload: unknown, baseUrl: string, status = 200) {
  if (route.request().method() === "OPTIONS") {
    await route.fulfill({ status: 204, headers: corsHeaders(baseUrl) });
    return;
  }
  await route.fulfill({
    status,
    headers: {
      ...corsHeaders(baseUrl),
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
}

function userMessage(id: string, content: string) {
  return {
    id,
    role: "user",
    content,
    parts: [{ type: "text", text: content }],
    createdAt: "2026-07-24T09:00:00Z",
  };
}

function assistantText(id: string, content: string) {
  return {
    id,
    role: "assistant",
    content,
    parts: [{ type: "text", text: content }],
    createdAt: "2026-07-24T09:00:10Z",
  };
}

function toolMessage(
  id: string,
  toolCallId: string,
  toolName: string,
  result: Record<string, unknown>,
) {
  return {
    id,
    role: "assistant",
    content: "",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId,
        toolName,
        args: {},
        state: "result",
        result: JSON.stringify(result),
      },
    }],
    createdAt: "2026-07-24T09:00:10Z",
  };
}

function capabilityCandidates() {
  return Array.from({ length: 20 }, (_, index) => ({
    skill_id: `skill-${index + 1}`,
    skill_name: `能力 ${index + 1}`,
    execution_route: "child_run",
  }));
}

function scenarioData(scenario: ChatConversationScenario) {
  if (scenario === "plain") {
    const output = "这是一条普通回答。重点已经直接放在对话正文里，不需要额外的结果卡片。";
    return {
      messages: [
        userMessage("plain-user", "帮我总结这段资料。"),
        {
          id: "plain-assistant",
          role: "assistant",
          content: output,
          parts: [
            {
              type: "tool-invocation",
              toolInvocation: {
                toolCallId: "tool-plain",
                toolName: "default_agent",
                args: {},
                state: "result",
                result: JSON.stringify({
                  skill_name: "助手",
                  output,
                  output_format: "markdown",
                  run_id: "run-plain",
                  trace: {
                    steps: [{
                      tool: "evidence_token_contract_finalize",
                      status: "not_found",
                    }],
                  },
                  artifact_metas: [{
                    artifact_id: "artifact-plain",
                    title: "Default Agent 输出",
                    content_type: "markdown",
                    current_version: 1,
                    editable: true,
                    source_type: "job_run",
                  }],
                }),
              },
            },
            { type: "text", text: output },
          ],
          createdAt: "2026-07-24T09:00:10Z",
        },
      ],
      progress: {},
    };
  }

  if (scenario === "selection") {
    return {
      messages: [
        userMessage("selection-user", "帮我做一份演示文稿。"),
        toolMessage("selection-assistant", "tool-selection", "default_agent", {
          run_id: "run-selection",
        }),
      ],
      progress: {
        "tool-selection": {
          runId: "run-selection",
          status: "success",
          events: [{
            seq: 1,
            event_type: "tool_call_finished",
            status: "done",
            label: "请选择能力",
            payload: {
              tool: "request_skill_selection",
              selection: {
                reason: "ambiguous",
                candidates: capabilityCandidates(),
              },
            },
          }],
        },
      },
    };
  }

  if (scenario === "running-result") {
    return {
      messages: [
        userMessage("running-user", "生成一份摘要。"),
        toolMessage("running-assistant", "tool-running", "run_skill", {
          run_id: "run-running",
          skill_name: "摘要能力",
          output: "可用结果已经生成，即使运行状态仍在收尾也不能把结果隐藏。",
          output_format: "text",
        }),
        toolMessage("cancelled-assistant", "tool-cancelled", "run_skill", {
          run_id: "run-cancelled",
          skill_name: "摘要能力",
          output: "取消前已经生成的可用内容仍然保留。",
          output_format: "text",
        }),
      ],
      progress: {
        "tool-running": {
          runId: "run-running",
          status: "running",
          events: [{
            seq: 1,
            event_type: "tool_call_started",
            status: "running",
            label: "正在整理",
          }],
        },
        "tool-cancelled": {
          runId: "run-cancelled",
          status: "cancelled",
          events: [{
            seq: 1,
            event_type: "cancelled",
            status: "cancelled",
            label: "已取消",
          }],
        },
      },
    };
  }

  if (scenario === "multi-artifact") {
    return {
      messages: [
        userMessage("artifact-user", "生成 PPT 和配套说明。"),
        toolMessage("artifact-assistant", "tool-artifacts", "run_skill", {
          run_id: "run-artifacts",
          skill_name: "演示文稿",
          output: "演示文稿和说明文件已经生成。",
          output_format: "markdown",
          artifacts: [
            { name: "slides.pptx", path: "output/slides.pptx", size_bytes: 20480 },
            { name: "notes.md", path: "output/notes.md", size_bytes: 2048 },
          ],
        }),
      ],
      progress: {},
    };
  }

  if (scenario === "grounded") {
    const answer = assistantText(
      "grounded-assistant",
      "口服过量苯妥英钠可能出现心律失常，用药期间需进行心脏监测。",
    );
    return {
      messages: [
        userMessage("grounded-user", "文档对心脏监测有什么要求？"),
        {
          ...answer,
          parts: [
            {
              type: "tool-invocation",
              toolInvocation: {
                toolCallId: "pinned-grounded-download",
                toolName: "run_skill",
                args: {},
                state: "result",
                result: JSON.stringify({
                  run_id: "run-grounded-download",
                  artifacts: [{
                    name: "grounded-evidence.md",
                    path: "output/grounded-evidence.md",
                    size_bytes: 4096,
                  }],
                }),
              },
            },
            ...answer.parts,
          ],
          documentGroundedAnswer: {
            answer_status: "covered_by_approved_knowledge",
            knowledge_citations: [{
              item_id: "item-1",
              claim_text: "用药期间需进行心脏监测。",
              source_refs: [{
                source_key: "approved_1234567890abcdef1234567890abcdef",
                doc_id: "document-1",
                doc_title: "苯妥英钠用药指南",
                page_no: 5,
                quote_text: "口服过量可能出现心律失常，用药期间需进行心脏监测。",
                quote_hash: "sha256:e2e",
              }],
            }],
            raw_block_matches: [],
            limitations: ["应结合患者个体情况判断。"],
          },
        },
      ],
      progress: {},
      documentContext: JSON.stringify({
        context_type: "distilled_document_validation",
        document_id: "document-1",
        version_id: "version-1",
        version_number: 1,
        source_title: "苯妥英钠用药指南",
      }),
    };
  }

  if (scenario === "partial") {
    return {
      messages: [
        userMessage("partial-user", "查询并整理公开资料。"),
        toolMessage("partial-assistant", "tool-partial", "run_skill", {
          run_id: "run-partial",
          skill_name: "资料整理",
          output: "核心结论已经整理完成；一个外部网页未能读取。",
          output_format: "text",
          warnings: [{
            code: "network_restricted",
            message: "一个外部网页未能读取",
            severity: "warning",
          }],
        }),
      ],
      progress: {
        "tool-partial": {
          runId: "run-partial",
          status: "failed",
          events: [{
            seq: 1,
            event_type: "tool_call_failed",
            status: "failed",
            label: "读取外部网页",
            detail: "网络访问受限",
            payload: {
              reason_code: "network_restricted",
              severity: "warning",
              affects_result: true,
            },
          }],
        },
      },
    };
  }

  return {
    messages: [
      userMessage("failure-user", "执行一个无法完成的任务。"),
      toolMessage("failure-assistant", "tool-failure", "run_skill", {
        run_id: "run-failure",
      }),
    ],
    progress: {
      "tool-failure": {
        runId: "run-failure",
        status: "failed",
        events: [{
          seq: 1,
          event_type: "failed",
          status: "failed",
          label: "执行失败",
          detail: "运行环境暂不可用",
        }],
      },
    },
  };
}

function sessionItem(id: string, title: string) {
  return {
    session_id: id,
    title,
    user_id: "fixture-user",
    status: "active",
    model_name: "model-default",
    message_count: 2,
    last_message_at: "2026-07-24T09:00:10Z",
    created_at: "2026-07-24T09:00:00Z",
    updated_at: "2026-07-24T09:00:10Z",
    default_skill_id: null,
    default_skill_name: null,
    default_skill_status: null,
    artifactsEnabled: true,
  };
}

export async function mockChatConversation(
  page: Page,
  scenario: ChatConversationScenario,
  options: MockOptions,
): Promise<ChatFixtureDiagnostics> {
  const role = options.role ?? "member";
  const accessProfile = options.accessProfile ?? "standard";
  const diagnostics: ChatFixtureDiagnostics = {
    submittedMessages: [],
    unexpectedApiRequests: [],
  };
  const currentId = `e2e-chat-${scenario}`;
  const data = scenarioData(scenario);
  const currentSession = {
    ...sessionItem(currentId, scenarioTitles[scenario]),
    runtime_kind: options.runtimeKind ?? "legacy",
    runtime_lifecycle_state: "open",
    runtime_assigned_at: options.runtimeKind === "pi_v1" ? "2026-07-24T09:00:00Z" : null,
    messages: data.messages,
    runProgressByToolCall: data.progress,
    server_now: "2026-07-24T09:00:20Z",
    document_context_json: "documentContext" in data ? data.documentContext : null,
  };
  const listItems = [
    currentSession,
    sessionItem("e2e-chat-recent-1", "最近的病例讨论"),
    sessionItem("e2e-chat-recent-2", "资料整理"),
    sessionItem("e2e-chat-recent-3", "周报生成"),
  ];

  await page.route(`${options.apiBaseUrl}/**`, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^\/api\/v1/, "");

    if (request.method() === "OPTIONS") {
      await json(route, {}, options.baseUrl);
      return;
    }
    if (path === "/auth/me") {
      await json(route, envelope({
        user_id: `${role}-fixture`,
        username: role,
        display_name: role === "admin" ? "管理员" : role === "viewer" ? "只读用户" : "药师成员",
        role,
        access_profile: accessProfile,
        department: null,
        is_department_head: false,
        is_clinical_reviewer: false,
      }), options.baseUrl);
      return;
    }
    if (path === "/branding") {
      await json(route, envelope({ app_name: "MedAI OS" }), options.baseUrl);
      return;
    }
    if (path === "/features") {
      await json(route, {
        chat: true,
        product_shell_v1: true,
        agent_catalog_v1: true,
        skill_market: true,
        skill_studio: true,
        product_registry_v1: true,
      }, options.baseUrl);
      return;
    }
    if (path === "/chat/models") {
      await json(route, {
        runtime_kind: options.runtimeKind ?? "legacy",
        selection_locked: options.runtimeKind === "pi_v1",
        models: [
          { id: "model-default", name: "默认模型", default: true },
          { id: "model-fast", name: "快速模型", default: false },
        ],
      }, options.baseUrl);
      return;
    }
    if (path === `/chat/sessions/${currentId}/messages` && request.method() === "DELETE") {
      if (request.headers()["idempotency-key"] === undefined) {
        await json(route, { detail: "idempotency_key_required" }, options.baseUrl, 422);
        return;
      }
      await json(route, {
        operation_id: "e2e-reset-operation",
        action: "reset",
        state: "accepted",
        status_url: `/api/v1/chat/sessions/${currentId}/lifecycle-operations/e2e-reset-operation`,
      }, options.baseUrl, 202);
      return;
    }
    if (
      path === `/chat/sessions/${currentId}/lifecycle-operations/e2e-reset-operation`
      && request.method() === "GET"
    ) {
      await json(route, {
        operation_id: "e2e-reset-operation",
        action: "reset",
        state: "succeeded",
        error_code: null,
      }, options.baseUrl);
      return;
    }
    if (path === "/skills") {
      await json(route, envelope([{
        skill_id: "skill-report",
        skill_name: "报告生成",
        skill_code: "report_generator",
        skill_category: "办公",
        applicable_review_type: "prescription",
        status: "published",
        execution_profile: "general_flexible",
        created_at: "2026-07-24T00:00:00Z",
        updated_at: "2026-07-24T00:00:00Z",
      }]), options.baseUrl);
      return;
    }
    if (path === "/document-distillation/current-documents") {
      await json(route, envelope({
        documents: scenario === "grounded" ? [{
          document_id: "document-1",
          title: "苯妥英钠用药指南",
          source_title: "苯妥英钠用药指南",
          current_version_id: "version-1",
          current_version_number: 1,
        }] : [],
      }), options.baseUrl);
      return;
    }
    if (path === "/library/files/saved-artifacts" && request.method() === "GET") {
      await json(route, envelope({ items: [] }), options.baseUrl);
      return;
    }
    if (path === "/chat/sessions" && request.method() === "GET") {
      await json(route, { items: listItems, total: listItems.length }, options.baseUrl);
      return;
    }
    if (path === `/chat/sessions/${currentId}` && request.method() === "GET") {
      await json(route, currentSession, options.baseUrl);
      return;
    }
    if (path === `/chat/sessions/${currentId}/messages` && request.method() === "POST") {
      const body = request.postDataJSON() as Record<string, unknown>;
      diagnostics.submittedMessages.push(body);
      await route.fulfill({
        status: 200,
        headers: {
          ...corsHeaders(options.baseUrl),
          "Content-Type": "text/plain; charset=utf-8",
          "x-vercel-ai-data-stream": "v1",
        },
        body: [
          '0:"能力选择已提交。"',
          'e:{"finishReason":"stop","usage":{"promptTokens":0,"completionTokens":0},"isContinued":false}',
          'd:{"finishReason":"stop","usage":{"promptTokens":0,"completionTokens":0}}',
          "",
        ].join("\n"),
      });
      return;
    }
    if (path.startsWith("/chat/artifacts/") && request.method() === "GET") {
      await route.fulfill({
        status: 200,
        headers: {
          ...corsHeaders(options.baseUrl),
          "Content-Type": path.endsWith(".pptx")
            ? "application/vnd.openxmlformats-officedocument.presentationml.presentation"
            : "text/markdown",
          "Content-Disposition": `attachment; filename="${path.split("/").pop() || "artifact"}"`,
        },
        body: path.endsWith(".pptx") ? "fixture-pptx" : "# 配套说明",
      });
      return;
    }
    if (path.endsWith("/artifacts") && request.method() === "GET") {
      await json(route, { artifacts: [], uploads: [] }, options.baseUrl);
      return;
    }

    diagnostics.unexpectedApiRequests.push(`${request.method()} ${path}`);
    await json(route, envelope({}), options.baseUrl);
  });

  return diagnostics;
}
