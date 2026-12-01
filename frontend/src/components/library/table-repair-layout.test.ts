import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

test("核对表格窗口不全屏时盖过 modal 的 560px 宽度，两栏不被截断", () => {
  const css = read("../../app/clinical.css");
  const modal = css.indexOf('[data-slot="sheet-content"][data-overlay-kind="modal"] {');
  const repair = css.indexOf('[data-slot="sheet-content"][data-table-repair-sheet="true"] {\n  width:');
  assert.ok(modal >= 0 && repair > modal, "repair width rule comes after (and so overrides) the modal width");
  assert.match(css.slice(repair, css.indexOf("}", repair)), /width: min\(1440px, calc\(100vw - 32px\)\) !important/);
});

test("资料库页面文字不出现 MinerU 这类技术词", () => {
  for (const path of ["./DocumentParsedContentDrawer.tsx", "./FileDetailPanel.tsx", "./FileMaintenanceDrawer.tsx", "../kb/KbPreviewDrawer.tsx"]) {
    const visible = read(path).split("\n").filter((line) => !/^\s*(\/\/|\*|\/\*)/.test(line))
      .flatMap((line) => line.match(/["'`>][^"'`<>{}]*MinerU[^"'`<>{}]*/g) ?? []);
    assert.deepEqual(visible, [], path);
  }
});
