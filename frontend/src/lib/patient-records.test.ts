import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSidebarData } from "../components/layout/sidebar-data";
import { canAccessProductCapability, matchProductCapability } from "./product-capabilities";
import {
  ONLY_ACTIVE_VERSION_VOID_DESCRIPTION,
  buildIdentityValues,
  canWritePatientRecords,
  candidateBox,
  identifierExcerpt,
  initialCandidateSelection,
  modificationBasis,
  needsModificationBasis,
  parseRecordFilters,
  patientRecordDisplay,
  encounterLocationDisplay,
  patientRecordError,
  patientRecordRunReady,
  patientRecordNotReadyReason,
  versionStatusLabel,
  PATIENT_RECORD_FACTS_PAUSED,
  uniqueIdentifiers,
  recordFilterUrl,
  safeListReturn,
  voidVersionDescription,
  type IdentityCandidate,
} from "./patient-records";
import type { PatientRecordEncounter, PatientRecordVersion } from "./api";

test("oversized medication index explains how to narrow the question", () => {
  assert.equal(patientRecordError({ status: 500, detail: "patient_record_initial_delivery_target_exceeded" }),
    "本次用药条目较多，改为编号索引后仍超出读取容量。请按具体药名或药类拆开提问。");
});

const candidates: IdentityCandidate[] = [
  { candidate_id: "a", field: "medical_record_no", value: "001", snippet: "病案号001", page_no: 1 },
  { candidate_id: "b", field: "medical_record_no", value: "002", snippet: "病案号002", page_no: 2 },
  { candidate_id: "c", field: "inpatient_no", value: "IP9", snippet: "住院号IP9", page_no: 1 },
];

test("conflicting recognized numbers require a choice; single values are preselected", () => {
  assert.deepEqual(initialCandidateSelection(candidates), { inpatient_no: "c" });
  const values = buildIdentityValues(
    candidates,
    { medical_record_no: "b", inpatient_no: "c" },
    {},
    [],
  );
  assert.deepEqual(values, [
    { field: "medical_record_no", value: "002", candidate_id: "b" },
    { field: "inpatient_no", value: "IP9", candidate_id: "c" },
  ]);
  assert.equal(needsModificationBasis(candidates, values), false);
});

test("manual addition and recognized correction require a basis", () => {
  const values = buildIdentityValues(candidates, { inpatient_no: "c" }, { inpatient_no: "IP10" }, [
    { field: "manual_no", value: "  A-3  " },
  ]);
  assert.equal(needsModificationBasis(candidates, values), true);
  assert.equal(values[1].value, "A-3");
  assert.equal(modificationBasis("correction", ""), "识别有误，已按原件更正");
  assert.equal(modificationBasis("supplement", ""), "补充未识别到的号码");
  assert.equal(modificationBasis("other", ""), undefined);
  assert.equal(modificationBasis("other", "核对纸质原件"), "核对纸质原件");
});

test("parser coordinates highlight the right area after page rotation", () => {
  const candidate = {
    ...candidates[0],
    locations: [{ bbox: [10, 20, 30, 40], coordinate_space: "pymupdf_points" }],
    page_geometry: { width: 100, height: 200, rotation_matrix: [0, 1, -1, 0, 100, 0] },
  };
  assert.deepEqual(candidateBox(candidate), [60, 5, 20, 10]);
  assert.equal(candidateBox({ ...candidate, locations: [] }), null);
});

test("list filters round trip without putting search text in the URL", () => {
  const url = recordFilterUrl({
    status: "voided",
    processing: "pending",
    page: 3,
    uploader: "staff-2",
    qref: "opaque-ref",
  });
  assert.deepEqual(parseRecordFilters(new URL(url, "http://local").search), {
    status: "voided",
    processing: "pending",
    page: 3,
    uploader: "staff-2",
    qref: "opaque-ref",
  });
  assert.equal(url.includes("张某"), false);
  assert.equal(safeListReturn("https://other.example/"), "/patient-records");
  assert.equal(
    safeListReturn("/patient-records?q=张某&status=voided"),
    "/patient-records?status=voided",
  );
  assert.equal(identifierExcerpt("123456789012345678"), "123456789012345678");
  assert.equal(identifierExcerpt("123456789012345678", "national_id"), "123…5678");
});

test("HIS return URLs preserve tab and pagination without source filter values", () => {
  const url = "/patient-records?tab=his&hisPage=2";
  assert.equal(safeListReturn(url), url);
  assert.equal(recordFilterUrl(parseRecordFilters("tab=his&hisPage=2&mc_code=synthetic")), url);
  assert.equal(safeListReturn("/patient-records?tab=unknown&hisPage=-1"), "/patient-records");
});

test("both navigation branches expose records to standard users only", () => {
  const flags = {
    chatEnabled: true,
    studioEnabled: false,
    productShellEnabled: true,
    role: "viewer",
    accessProfile: "standard",
  };
  const product = buildSidebarData(flags).navGroups.flatMap((group) => group.items);
  assert.equal(
    product.some((item) => item.title === "病历" && item.url === "/patient-records"),
    true,
  );
  const legacy = buildSidebarData({ ...flags, productShellEnabled: false }).navGroups.flatMap(
    (group) => group.items,
  );
  assert.equal(
    legacy.some((item) => item.title === "病历中心" && item.url === "/patient-records"),
    true,
  );
  const chatFirst = buildSidebarData({ ...flags, accessProfile: "chat_first" }).navGroups.flatMap(
    (group) => group.items,
  );
  assert.equal(
    chatFirst.some((item) => item.url === "/patient-records"),
    false,
  );
});

test("chat first cannot enter any record route; viewer can read but cannot write", () => {
  for (const route of ["/patient-records", "/patient-records/uploads/a", "/patient-records/b"]) {
    const capability = matchProductCapability(route);
    assert.ok(capability);
    assert.equal(
      canAccessProductCapability(capability, { role: "member", accessProfile: "chat_first" }),
      false,
    );
    assert.equal(
      canAccessProductCapability(capability, { role: "viewer", accessProfile: "standard" }),
      true,
    );
  }
  assert.equal(canWritePatientRecords({ role: "viewer", access_profile: "standard" }), false);
  assert.equal(canWritePatientRecords({ role: "member", access_profile: "chat_first" }), false);
  assert.equal(canWritePatientRecords({ role: "member", access_profile: "standard" }), true);
});

test("patient display uses record number and hospital when name is absent", () => {
  const encounter = {
    display_summary: null,
    hospital: "济南市儿童医院",
    source: null,
    identifier_summary: [{ identifier_type: "medical_record_no", raw_value: "1217263" }],
  } as PatientRecordEncounter;
  assert.deepEqual(patientRecordDisplay(encounter), {
    title: "病案号 1217263 · 济南市儿童医院",
    subtitle: "",
  });
  assert.deepEqual(patientRecordDisplay({ ...encounter, display_summary: "张某" }), {
    title: "张某",
    subtitle: "病案号 1217263 · 济南市儿童医院",
  });
  assert.equal(patientRecordDisplay({
    ...encounter,
    identifier_summary: [{ identifier_type: "medical_record_no", raw_value: "124010052" }],
  }).title, "病案号 124010052 · 济南市儿童医院");
  assert.equal(patientRecordDisplay({
    ...encounter, hospital: null, hospital_values: ["济南市儿童医院", "另一医院"],
  }).title, "病案号 1217263 · 济南市儿童医院、另一医院");
});

test("hospital and source codes shared across fields appear once", () => {
  assert.equal(encounterLocationDisplay({
    hospital: " 示例医院 ", hospital_values: [],
    source_values: ["示例医院", " H2000 ", "H2000"],
  }), "示例医院 / H2000");
  assert.equal(encounterLocationDisplay({hospital: "H2000", source: " H2000 "}), "H2000");
});

test("voiding the only active version explains that the record will be hidden", () => {
  assert.equal(voidVersionDescription(1, 1), ONLY_ACTIVE_VERSION_VOID_DESCRIPTION);
  assert.match(ONLY_ACTIVE_VERSION_VOID_DESCRIPTION, /原件和处理结果会保留/);
  assert.match(voidVersionDescription(2, 3), /其他有效版本仍可使用/);
});

test("numbers confirmed by several versions are shown once", () => {
  const items = [
    { identifier_type: "medical_record_no", raw_value: "590905" },
    { identifier_type: "admission_count", raw_value: "7" },
    { identifier_type: "medical_record_no", raw_value: "590905" },
    { identifier_type: "admission_count", raw_value: "7 " },
    { identifier_type: "inpatient_no", raw_value: "7" },
  ];
  assert.deepEqual(uniqueIdentifiers(items).map((i) => `${i.identifier_type}=${i.raw_value.trim()}`),
    ["medical_record_no=590905", "admission_count=7", "inpatient_no=7"]);
});


test("unchanged inpatient number and admission date preserve recognized bytes and need no basis", () => {
  const found: IdentityCandidate[] = [
    { candidate_id: "inpatient", field: "inpatient_no", value: "123456", snippet: "住院号123456", page_no: 1 },
    { candidate_id: "date", field: "admission_date", value: "2026-10-20 ", snippet: "入院日期2026-10-20 ", page_no: 1 },
  ];
  const values = buildIdentityValues(found, initialCandidateSelection(found), {}, []);
  assert.equal(values.length, 2);
  assert.equal(needsModificationBasis(found, values), false);
  assert.equal(values[1].value, found[1].value);
  assert.equal(needsModificationBasis(found, buildIdentityValues(found, initialCandidateSelection(found), {inpatient_no: "654321"}, [])), true);
});

test("paused classification: runnable when the directory is ready, and the paused code has its own message", () => {
  const version = (classification: NonNullable<PatientRecordVersion["processing"]>["classification"]) => ({
    version_id: "v", status: "active", processing_status: "success",
    processing: { recognition: { status: "success" }, classification },
  }) as unknown as PatientRecordVersion;
  assert.equal(patientRecordRunReady(version({ status: "paused", has_published: false, run_ready: true })), true);
  assert.equal(patientRecordRunReady(version({ status: "paused", has_published: false, run_ready: false })), false);
  // Older payloads without run_ready keep the published-facts rule.
  assert.equal(patientRecordRunReady(version({ status: "published", has_published: true })), true);
  assert.equal(patientRecordRunReady(version({ status: "pending", has_published: false })), false);
  assert.equal(patientRecordNotReadyReason(version({ status: "paused", has_published: false, run_ready: false })), "文书目录还在整理，完成后可运行");
  assert.equal(patientRecordNotReadyReason(version({ status: "pending", has_published: false })), "病历分类信息还在整理，完成后再运行");
  assert.equal(patientRecordNotReadyReason(), "病历还在整理，完成后可运行");
  assert.equal(patientRecordNotReadyReason({processing:{directory:{status:"complete"},classification:{status:"paused",run_ready:false}}}), "病历暂不可运行，请查看详情");
  assert.equal(versionStatusLabel(version({ status: "paused", has_published: false, run_ready: true })), "可运行（分类信息已暂停）");
  assert.equal(patientRecordError({ status: 409, detail: { code: "PATIENT_RECORD_FACTS_PAUSED" } }), PATIENT_RECORD_FACTS_PAUSED);
  assert.equal(patientRecordError({ status: 409, detail: "PATIENT_RECORD_FACTS_PAUSED" }), PATIENT_RECORD_FACTS_PAUSED);
});
