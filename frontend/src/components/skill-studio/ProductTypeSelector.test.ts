import {
  PHASE1_INPATIENT_PRODUCT_OPTION,
  buildProductTypeSelectorSections,
  type ProductTypeOption,
} from "./ProductTypeSelector";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (error) {
    failed += 1;
    console.log(`  ✗ ${name}`);
    console.log(`    ${error}`);
  }
}

function assert(condition: boolean, message = "assertion failed") {
  if (!condition) throw new Error(message);
}

const registryOptions: ProductTypeOption[] = [
  {
    artifactKind: "product:medication_analysis_case_review",
    productId: "medication_analysis_case_review",
    title: "用药点评",
    description: "创建用药点评方法。",
    enabled: true,
    source: "product_registry",
    supportStatus: "supported",
  },
  {
    artifactKind: "product:chart_qc_case_review",
    productId: "chart_qc_case_review",
    title: "病历质控",
    description: "创建病历质控方法。",
    enabled: true,
    source: "product_registry",
    supportStatus: "supported",
  },
  {
    artifactKind: "product:yibao_appeal",
    productId: "yibao_appeal",
    title: "医保申诉",
    description: "创建医保申诉方法。",
    enabled: true,
    source: "product_registry",
    supportStatus: "pilot",
  },
  {
    artifactKind: "product:followup_plan",
    productId: "followup_plan",
    title: "随访计划",
    description: "创建随访计划。",
    enabled: false,
    source: "product_registry",
    supportStatus: "planned",
    missingCapabilities: ["runtime_not_productized"],
  },
];

console.log("ProductTypeSelector section tests:");

test("admin declutter keeps registry products primary and collapses legacy entries", () => {
  const sections = buildProductTypeSelectorSections({
    registryActive: true,
    registryOptions,
    legacyOptions: [PHASE1_INPATIENT_PRODUCT_OPTION],
    displayMode: "admin_declutter",
  });

  assert(sections.primaryGroups.length === 1, "expected one primary group");
  assert(sections.primaryGroups[0].key === "registry", "expected registry group to be primary");
  assert(sections.primaryGroups[0].options.length === 3, "expected ready and pilot registry options to remain primary");
  assert(
    sections.primaryGroups[0].options.some((option) => option.supportStatus === "pilot"),
    "expected pilot products to stay in the registry group",
  );
  assert(
    !sections.primaryGroups[0].options.some((option) => option.enabled === false),
    "expected unavailable products to stay out of the primary registry group",
  );
  assert(sections.legacyGroups.length === 1, "expected legacy group to remain available");
  assert(sections.legacyGroups[0].options[0].title === "住院药历", "expected real legacy path not to be dropped");
  assert(!sections.showLegacyParametersInPrimary, "legacy parameters should leave the primary view");
  assert(sections.collapseLegacyGroups, "legacy group should be collapsed in declutter mode");
});

test("full mode preserves the historical mixed selector behavior", () => {
  const sections = buildProductTypeSelectorSections({
    registryActive: true,
    registryOptions,
    legacyOptions: [PHASE1_INPATIENT_PRODUCT_OPTION],
    displayMode: "full",
  });

  assert(sections.primaryGroups.length === 2, "expected registry and legacy groups together");
  assert(sections.primaryGroups[0].key === "registry", "expected registry first");
  assert(sections.primaryGroups[0].options.length === 4, "expected full mode to keep all registry options");
  assert(sections.primaryGroups[1].key === "legacy", "expected legacy second");
  assert(sections.legacyGroups.length === 0, "expected no separate collapsed legacy group");
  assert(sections.showLegacyParametersInPrimary, "full mode should keep legacy parameters visible");
});

test("admin declutter falls back to legacy primary when registry is unavailable", () => {
  const sections = buildProductTypeSelectorSections({
    registryActive: false,
    registryOptions: [],
    legacyOptions: [PHASE1_INPATIENT_PRODUCT_OPTION],
    displayMode: "admin_declutter",
  });

  assert(sections.primaryGroups.length === 1, "expected fallback primary group");
  assert(sections.primaryGroups[0].key === "legacy", "expected legacy fallback");
  assert(sections.legacyGroups.length === 0, "expected no collapsed legacy when it is the only fallback");
  assert(sections.showLegacyParametersInPrimary, "fallback legacy needs its parameters visible");
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
