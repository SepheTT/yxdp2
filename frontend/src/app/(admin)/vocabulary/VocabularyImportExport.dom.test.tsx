import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import type { VocabularyDetail } from "../../../lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1/vocabulary",
});
for (const key of [
  "window",
  "document",
  "navigator",
  "HTMLElement",
  "HTMLInputElement",
  "Element",
  "Node",
  "NodeFilter",
  "DocumentFragment",
  "MutationObserver",
  "Event",
  "CustomEvent",
  "FocusEvent",
  "KeyboardEvent",
] as const) {
  Object.defineProperty(globalThis, key, {
    value: key === "window" ? dom.window : dom.window[key],
    configurable: true,
  });
}
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "getComputedStyle", {
  value: dom.window.getComputedStyle.bind(dom.window),
  configurable: true,
});
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => "synthetic", setItem() {}, removeItem() {} },
  configurable: true,
});
let uploads = 0,
  confirms = 0,
  saved = 0,
  fail = "",
  receivedAdopt: number[] = [],
  downloads = 0;
const values = ["用药频次", "院频", "bid", "bid", "合成依据", "已启用", "否"];
const preview = {
  revision: 4,
  rows: [values, values, values],
  items: [
    { row: 2, values, status: "new", reason: "将保存到医院草稿。" },
    {
      row: 3,
      values,
      status: "conflict",
      reason: "默认保留现有。",
      existing: { concept_id: "qd", reason: "现有依据" },
    },
    { row: 4, values, status: "invalid", reason: "合成无效原因" },
  ],
};
const apiPath = require.resolve("../../../lib/api");
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    previewVocabularyImport: async () => {
      uploads++;
      if (fail) throw Error(fail);
      return preview;
    },
    confirmVocabularyImport: async (
      _id: string,
      _p: unknown,
      adopt: number[],
    ) => {
      confirms++;
      receivedAdopt = adopt;
      if (fail) throw Error(fail);
      return {
        success: 1,
        skipped: 1,
        failed: 1,
        failures: [{ row: 4, values, reason: "合成无效原因" }],
      };
    },
    exportVocabulary: async () => {
      if (fail) throw Error(fail);
      return new Blob(["合成表格"]);
    },
  },
} as never;
URL.createObjectURL = () => "blob:synthetic";
URL.revokeObjectURL = () => {};
dom.window.HTMLAnchorElement.prototype.click = () => {
  downloads++;
};
const { render, screen, fireEvent, waitFor, cleanup } =
  require("@testing-library/react") as typeof import("@testing-library/react");
const { VocabularyImportExport } =
  require("./VocabularyImportExport") as typeof import("./VocabularyImportExport");
const detail = {
  scope_id: "hospital-a",
  kind: "hospital",
  revision: 4,
  concepts: [{ concept_id: "bid", dimension: "frequency", label: "每日两次" }],
} as VocabularyDetail;
const setup = (d = detail) =>
  render(
    <VocabularyImportExport
      detail={d}
      disabled={false}
      onSaved={() => saved++}
    />,
  );
const file = new dom.window.File(["合成数据"], "vocabulary.csv", {
  type: "text/csv",
});
async function upload() {
  fireEvent.click(screen.getByRole("button", { name: "导入词库" }));
  fireEvent.change(screen.getByLabelText("上传词库文件"), {
    target: { files: [file] },
  });
  await screen.findByText("合成无效原因");
}
async function main() {
  setup();
  await upload();
  assert.equal(uploads, 1);
  assert.equal(confirms, 0);
  assert.equal(
    (screen.getByLabelText("第3行冲突处理") as HTMLSelectElement).value,
    "keep",
  );
  fireEvent.click(screen.getByText("冲突全部采用导入"));
  assert.equal(
    (screen.getByLabelText("第3行冲突处理") as HTMLSelectElement).value,
    "adopt",
  );
  fireEvent.click(screen.getByText("冲突全部保留现有"));
  fireEvent.change(screen.getByLabelText("第3行冲突处理"), {
    target: { value: "adopt" },
  });
  fireEvent.click(screen.getByText("确认导入并保存草稿"));
  await screen.findByText(/成功1行，跳过1行，失败1行/);
  assert.deepEqual(receivedAdopt, [3]);
  fireEvent.click(screen.getByText("下载失败清单"));
  assert.equal(downloads, 1);
  fireEvent.click(screen.getByText("完成"));
  assert.equal(saved, 1);
  cleanup();
  console.log(
    "PASS 1 预览无写入、逐行和批量冲突选择、确认数量、失败清单、刷新",
  );

  setup();
  await upload();
  fail = "TERMINOLOGY_DRAFT_REVISION_CONFLICT";
  fireEvent.click(screen.getByText("确认导入并保存草稿"));
  assert.match(
    (await screen.findByRole("alert")).textContent || "",
    /其他人修改/,
  );
  cleanup();
  fail = "";
  console.log("PASS 2 保存冲突提示且不报成功");

  setup();
  fail = "您没有操作权限，请联系管理员。";
  fireEvent.click(screen.getByText("导入词库"));
  fireEvent.change(screen.getByLabelText("上传词库文件"), {
    target: { files: [file] },
  });
  assert.match(
    (await screen.findByRole("alert")).textContent || "",
    /没有操作权限/,
  );
  assert.equal(screen.queryByText("确认导入并保存草稿"), null);
  cleanup();
  fail = "";
  console.log("PASS 3 上传权限失败不能确认");

  setup();
  const prior = uploads;
  fireEvent.click(screen.getByText("导入词库"));
  fireEvent.change(screen.getByLabelText("上传词库文件"), {
    target: { files: [new dom.window.File(["x"], "wrong.txt")] },
  });
  assert.match(screen.getByRole("alert").textContent || "", /不超过2MB/);
  assert.equal(uploads, prior);
  cleanup();
  console.log("PASS 4 非法文件在上传前提示");

  setup({ ...detail, kind: "public" } as never);
  assert.equal(screen.queryByText("导入词库"), null);
  fireEvent.click(screen.getByText("导出Excel"));
  await waitFor(() => assert.equal(downloads, 2));
  fireEvent.click(screen.getByText("导出CSV"));
  await waitFor(() => assert.equal(downloads, 3));
  cleanup();
  console.log("PASS 5 公共只读无导入，Excel及CSV下载");

  setup();
  fail = "您没有导出词库的权限。";
  fireEvent.click(screen.getByText("导出CSV"));
  assert.match(
    (await screen.findByRole("alert")).textContent || "",
    /没有导出词库的权限/,
  );
  cleanup();
  fail = "";
  console.log("PASS 6 导出权限失败反馈");

  let role = "viewer";
  const authPath = require.resolve("../../../lib/auth-context");
  require.cache[authPath] = {
    id: authPath,
    filename: authPath,
    loaded: true,
    exports: {
      useAuth: () => ({
        user: { role, access_profile: "standard", is_clinical_reviewer: false },
      }),
    },
  } as never;
  for (const [path, name] of [
    ["../../../components/layout/header", "Header"],
    ["../../../components/layout/main", "Main"],
  ]) {
    const resolved = require.resolve(path);
    require.cache[resolved] = {
      id: resolved,
      filename: resolved,
      loaded: true,
      exports: {
        [name]: ({ children }: { children: React.ReactNode }) => (
          <div>{children}</div>
        ),
      },
    } as never;
  }
  const Page = require("./page").default;
  for (role of ["viewer", "member"]) {
    render(<Page />);
    assert.ok(screen.getByText("只有管理员和获授权的审核药师可以维护词库。"));
    assert.equal(screen.queryByText("导出Excel"), null);
    assert.equal(screen.queryByText("导入词库"), null);
    cleanup();
  }
  console.log("PASS 7 只读用户及普通成员页面无导入导出入口");
}
main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
