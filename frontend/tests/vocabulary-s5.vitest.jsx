import React from "react";
import { beforeEach, afterEach, describe, it, expect, vi } from "vitest";
import {
  render,
  screen,
  fireEvent,
  waitFor,
  cleanup,
} from "@testing-library/react";
const mocks = vi.hoisted(() => ({
  scopes: vi.fn(),
  detail: vi.fn(),
  candidates: vi.fn(),
  review: vi.fn(),
  publish: vi.fn(),
  save: vi.fn(),
  create: vi.fn(),
  rename: vi.fn(),
  toast: vi.fn(),
}));
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual("@/lib/api");
  return {
    ...actual,
    listVocabularyScopes: mocks.scopes,
    getVocabularyScope: mocks.detail,
    listVocabularyCandidates: mocks.candidates,
    reviewVocabularyCandidates: mocks.review,
    publishVocabularyScope: mocks.publish,
    saveVocabularyDraft: mocks.save,
    createVocabularyScope: mocks.create,
    renameVocabularyHospital: mocks.rename,
  };
});
vi.mock("sonner", () => ({ toast: { success: mocks.toast } }));
// Retain accessible labels and selection semantics; portal positioning belongs to Radix.
vi.mock("@/components/ui/select", () => ({
  Select: ({ value, onValueChange, disabled, children }) => (
    <div>
      <select
        aria-label={children[0].props["aria-label"]}
        value={value}
        disabled={disabled}
        onChange={(e) => onValueChange(e.target.value)}
      >
        <option value="">请选择</option>
        {children[1].props.children}
      </select>
    </div>
  ),
  SelectTrigger: ({ children }) => children,
  SelectValue: () => null,
  SelectContent: ({ children }) => children,
  SelectItem: ({ value, children }) => (
    <option value={value}>{children}</option>
  ),
}));
import { VocabularyWorkspace } from "../src/app/(admin)/vocabulary/VocabularyWorkspace";
import {
  canAccessProductCapability,
  getProductCapability,
} from "../src/lib/product-capabilities";
import { buildSidebarData } from "../src/components/layout/sidebar-data";
const scope = {
  scope_id: "hospital-a",
  kind: "hospital",
  hospital_name_raw: "甲医院",
  approval_basis: "核对名称",
  revision: 4,
  active_release_id: null,
};
const alias = {
  text: "院频",
  dimension: "frequency",
  concept_id: "bid",
  reason: "院内用法",
};
const detail = () => ({
  ...scope,
  draft_json: { base_public_release_id: "base", aliases: [alias] },
  concepts: [
    { concept_id: "bid", label: "bid", dimension: "frequency" },
    { concept_id: "oral", label: "口服", dimension: "route" },
  ],
  diff: [
    {
      text: "院频",
      dimension: "frequency",
      change: "added",
      before: null,
      after: alias,
    },
  ],
  draft_hash: "h".repeat(64),
  base_outdated: false,
});
const row = (id = "c1", raw = "院频", dim = "frequency") => ({
  candidate_id: id,
  scope_id: "hospital-a",
  raw_text: raw,
  dimension: dim,
  revision: 7,
  status: "pending",
  decision: null,
  count: 2,
  sources: [
    {
      href: "/patient-records/e?version=v&page=2&unit=u",
      source_ref: { page_no: 2, row_no: 3 },
    },
  ],
});
beforeEach(() => {
  vi.clearAllMocks();
  mocks.scopes.mockResolvedValue({ items: [scope] });
  mocks.detail.mockResolvedValue(detail());
  mocks.candidates.mockResolvedValue({
    items: [row(), row("c2", "院频二")],
    total: 2,
  });
  mocks.review.mockResolvedValue({ reviewed: 2 });
  mocks.publish.mockResolvedValue({ release_id: "release" });
  mocks.save.mockResolvedValue(scope);
});
afterEach(cleanup);
async function ready(admin = true) {
  render(<VocabularyWorkspace isAdmin={admin} />);
  await screen.findByLabelText("选择院频");
}
async function selectBoth() {
  fireEvent.click(screen.getByText("选择本页"));
  fireEvent.change(screen.getByLabelText("对应含义"), {
    target: { value: "bid" },
  });
  fireEvent.change(screen.getByLabelText("审核理由"), {
    target: { value: "人工核对同含义" },
  });
}

describe("医院词库 S5", () => {
  it("批量确认携带候选和草稿版本，先写草稿；出处链接保持原位置", async () => {
    await ready();
    expect(screen.getByText("确认并收入草稿").disabled).toBe(true);
    await selectBoth();
    const links = screen.getAllByText("出处1 · 第2页 · 第3行");
    expect(links[0].getAttribute("href")).toContain("version=v&page=2&unit=u");
    fireEvent.click(screen.getByText("确认并收入草稿"));
    await waitFor(() =>
      expect(mocks.review).toHaveBeenCalledWith({
        items: [
          { candidate_id: "c1", revision: 7 },
          { candidate_id: "c2", revision: 7 },
        ],
        action: "confirm",
        reason: "人工核对同含义",
        scope_id: "hospital-a",
        scope_revision: 4,
        concept_id: "bid",
        override_public: false,
      }),
    );
    expect(mocks.publish).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(mocks.toast).toHaveBeenCalledWith("已收入草稿，发布后才生效。"),
    );
  });
  it("指定药师可拒绝和标歧义，不能看到发布和名称操作", async () => {
    await ready(false);
    expect(screen.queryByText("核对并发布")).toBeNull();
    expect(screen.queryByText("登记医院名称")).toBeNull();
    fireEvent.click(screen.getByLabelText("选择院频"));
    fireEvent.change(screen.getByLabelText("审核理由"), {
      target: { value: "含义无法确认" },
    });
    fireEvent.click(screen.getByText("标记含义不清"));
    await waitFor(() =>
      expect(mocks.review.mock.calls[0][0].action).toBe("ambiguous"),
    );
    await waitFor(() =>
      expect(screen.getByText("标记含义不清").disabled).toBe(true),
    );
    fireEvent.click(screen.getByLabelText("选择院频"));
    fireEvent.change(screen.getByLabelText("审核理由"), {
      target: { value: "不属于用药写法" },
    });
    fireEvent.click(screen.getByText("拒绝收录"));
    await waitFor(() =>
      expect(mocks.review.mock.calls[1][0].action).toBe("reject"),
    );
  });
  it("混合类别不能批量确认，医院不明不能写入医院草稿", async () => {
    mocks.candidates.mockResolvedValue({
      items: [row(), row("c2", "院途", "route")],
      total: 2,
    });
    await ready();
    fireEvent.click(screen.getByText("选择本页"));
    expect(screen.getByLabelText("对应含义").disabled).toBe(true);
    expect(screen.getByText("确认并收入草稿").disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("来源医院"), {
      target: { value: "unknown-source" },
    });
    await screen.findByText(/来源医院未明确/);
    fireEvent.click(screen.getByText("选择本页"));
    expect(screen.getByText("确认并收入草稿").disabled).toBe(true);
  });
  it("发布使用页面预览的版本和哈希；不调用浏览器原生对话框", async () => {
    const alert = vi.spyOn(window, "alert"),
      confirm = vi.spyOn(window, "confirm"),
      prompt = vi.spyOn(window, "prompt");
    await ready();
    fireEvent.click(screen.getByText("核对并发布"));
    await screen.findByRole("dialog");
    expect(mocks.publish).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("确认发布"));
    await waitFor(() =>
      expect(mocks.publish).toHaveBeenCalledWith(
        "hospital-a",
        4,
        "h".repeat(64),
      ),
    );
    expect(alert).not.toHaveBeenCalled();
    expect(confirm).not.toHaveBeenCalled();
    expect(prompt).not.toHaveBeenCalled();
    alert.mockRestore();
    confirm.mockRestore();
    prompt.mockRestore();
  });
  it("过期版本显示刷新说明，保留失败状态，不显示成功", async () => {
    const { ApiRequestError } = await import("@/lib/api");
    mocks.review.mockRejectedValue(new ApiRequestError(409, "conflict"));
    await ready();
    await selectBoth();
    fireEvent.click(screen.getByText("确认并收入草稿"));
    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      expect.stringContaining("内容已被其他人修改"),
    );
    expect(mocks.toast).not.toHaveBeenCalled();
  });
  it("停用只保存草稿，导航只向管理员或指定药师开放", async () => {
    await ready();
    fireEvent.click(screen.getByText("停用"));
    await waitFor(() =>
      expect(mocks.save).toHaveBeenCalledWith("hospital-a", 4, {
        base_public_release_id: "base",
        aliases: [{ ...alias, active: false }],
      }),
    );
    expect(mocks.publish).not.toHaveBeenCalled();
    const entry = getProductCapability("knowledge_admin.vocabulary");
    expect(canAccessProductCapability(entry, { role: "admin" })).toBe(true);
    expect(
      canAccessProductCapability(entry, {
        role: "member",
        isClinicalReviewer: true,
      }),
    ).toBe(true);
    expect(canAccessProductCapability(entry, { role: "member" })).toBe(false);
    expect(
      canAccessProductCapability(entry, {
        role: "viewer",
        isClinicalReviewer: true,
      }),
    ).toBe(false);
    expect(
      canAccessProductCapability(entry, {
        role: "admin",
        accessProfile: "chat_first",
      }),
    ).toBe(false);
    for (const shell of [false, true]) {
      const flags = {
        role: "member",
        chatEnabled: true,
        studioEnabled: false,
        productShellEnabled: shell,
      };
      expect(JSON.stringify(buildSidebarData(flags))).not.toContain(
        "/vocabulary",
      );
      expect(
        JSON.stringify(
          buildSidebarData({ ...flags, isClinicalReviewer: true }),
        ),
      ).toContain("/vocabulary");
    }
  });
});
