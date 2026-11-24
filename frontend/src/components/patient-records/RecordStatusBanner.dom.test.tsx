import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
const { renderToStaticMarkup } = require("react-dom/server") as {
  renderToStaticMarkup: (element: React.ReactElement) => string;
};
import { RecordStatusBanner } from "./RecordStatusBanner";
import type { PatientRecordVersion } from "@/lib/api";

const base: PatientRecordVersion = {
  version_id: "v",
  encounter_id: null,
  uploaded_by: "u",
  upload_sequence: 1,
  original_name: "record.pdf",
  file_size_bytes: 100,
  created_at: "2026-09-26",
  status: "active",
  revision: 1,
  processing_status: "awaiting_identity_confirmation",
  page_count: 119,
};

test("pending identity shows real received state and permits original reading", () => {
  const html = renderToStaticMarkup(
    <RecordStatusBanner
      version={base}
      identity={{
        status: "running",
        candidates: [],
        processed_pages: [],
        error_code: null,
        revision: 1,
      }}
    />,
  );
  assert.match(html, /原件已接收/);
  assert.match(html, /119 页/);
  assert.match(html, /可以先查看原件/);
  assert.doesNotMatch(html, /识别中.*\d+\/\d+/);
});

test("voided version keeps explicit recovery guidance", () => {
  const html = renderToStaticMarkup(<RecordStatusBanner version={{ ...base, status: "voided" }} />);
  assert.match(html, /第 1 版（2026\/09\/26）已作废/);
  assert.match(html, /已作废列表中恢复/);
});
