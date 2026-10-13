/**
 * Capability matrix Phase 0c DOM regression tests.
 * Run with: npm run test:capability-matrix
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import type { SkillPlatformProduct } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1/",
});

Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "HTMLAnchorElement", { value: dom.window.HTMLAnchorElement, configurable: true });
Object.defineProperty(globalThis, "HTMLButtonElement", { value: dom.window.HTMLButtonElement, configurable: true });
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.defineProperty(globalThis, "MouseEvent", { value: dom.window.MouseEvent, configurable: true });

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let passed = 0;
let failed = 0;

const baseProduct: SkillPlatformProduct = {
  product_id: "clinical_table_batch_review",
  title: "PPI 表格批量点评",
  description: "PPI table batch review",
  review_type: "clinical_table_batch",
  method_type: "ppi_medication_review",
  domain_variant: "ppi",
  runtime_adapter: "clinical_table_batch",
  skill_scope: "table_batch",
  execution_profile: "clinical_table_batch",
  canonical_creation_url: "/skill-studio/ai-create?product_id=clinical_table_batch_review",
  support_status: "pilot",
  pilot_signoff_required: true,
  accepts_file_types: ["xlsx"],
  needs_case_pdf: false,
  needs_kb_docs: true,
  needs_rule_assets: true,
  generates_rule_assets: false,
  uses_legacy_rule_reasoner: false,
  missing_capabilities: [],
  available: true,
  coming_soon: false,
  capability_bundle: {},
};

function product(overrides: Partial<SkillPlatformProduct>): SkillPlatformProduct {
  return { ...baseProduct, ...overrides };
}

async function run() {
  const { cleanup, render } = await import("@testing-library/react");
  const {
    CapabilityMatrixRow,
    getProductDisplayState,
    missingCapabilityReason,
  } = await import("../CapabilityMatrixClient");

  const AnchorLink = React.forwardRef<
    HTMLAnchorElement,
    React.AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }
  >(function AnchorLink(props, ref) {
    return <a ref={ref} {...props} />;
  });

  async function test(name: string, fn: () => void | Promise<void>) {
    cleanup();
    try {
      await fn();
      console.log(`  ✓ ${name}`);
      passed++;
    } catch (error) {
      console.error(`  ✗ ${name}`);
      console.error(`    ${error}`);
      failed++;
    }
  }

  function renderRow(item: SkillPlatformProduct) {
    return render(
      <table>
        <tbody>
          <CapabilityMatrixRow item={item} CreationLink={AnchorLink} />
        </tbody>
      </table>,
    );
  }

  console.log("CapabilityMatrixClient DOM regression tests:");
  await test("F15 all six legacy product entries use the form and explain processing selection", () => {
    for (const id of ['chart_qc_case_review', 'medication_analysis_case_review', 'medication_order_safety_case_review', 'clinical_table_batch_review', 'ppi_single_review', 'insurance_appeal']) {
      cleanup();
      const view = renderRow(product({ product_id: id, canonical_creation_url: `/skill-studio/ai-create?product_id=${id}` }));
      assert.equal(view.getByRole('link', { name: /创建/ }).getAttribute('href'), '/skill-studio/create?returnTo=%2Fskill-platform%2Fcapabilities');
      assert.ok(view.getByText('请在表单中选择处理类型'));
    }
  });


  await test("pilot signoff products keep an enabled creation link", () => {
    const item = product({});
    const display = getProductDisplayState(item);
    assert.equal(display.actionEnabled, true);
    assert.equal(display.primaryBadge.label, "Pilot 可用");
    assert.equal(display.secondaryBadges[0]?.label, "需 Pilot 签核");

    const view = renderRow(item);
    const link = view.getByRole("link", { name: /创建/ }) as HTMLAnchorElement;
    assert.equal(link.getAttribute("href"), "/skill-studio/create?returnTo=%2Fskill-platform%2Fcapabilities");
    assert.ok(view.getByText("请在表单中选择处理类型"));
    assert.match(view.container.textContent || "", /Pilot 可用/);
    assert.match(view.container.textContent || "", /需 Pilot 签核/);
    assert.equal(link.hasAttribute("disabled"), false);
    assert.equal(link.getAttribute("aria-disabled"), null);
  });

  await test("unavailable pilot gaps render disabled creation with friendly reasons", () => {
    const item = product({
      available: false,
      missing_capabilities: ["runtime_not_productized", "feature_flag_disabled:FEATURE_X"],
    });

    const view = renderRow(item);
    const button = view.getByRole("button", { name: /创建/ }) as HTMLButtonElement;
    assert.equal(button.disabled, true);
    assert.match(view.container.textContent || "", /Pilot 缺口/);
    assert.match(view.container.textContent || "", /运行能力尚未产品化/);
    assert.match(view.container.textContent || "", /功能开关未启用/);
    assert.doesNotMatch(view.container.textContent || "", /runtime_not_productized/);
  });

  await test("missing capability helper covers known and fallback values", () => {
    assert.equal(missingCapabilityReason("runtime_not_productized"), "运行能力尚未产品化");
    assert.equal(missingCapabilityReason("creator_template_missing"), "创建模板缺失");
    assert.equal(missingCapabilityReason("feature_flag_disabled:FEATURE_CLINICAL_TABLE_BATCH"), "功能开关未启用");
    assert.equal(missingCapabilityReason("unexpected_new_code"), "能力未就绪");
  });

  console.log(`\n${passed} passed, ${failed} failed`);
  cleanup();
  process.exit(failed > 0 ? 1 : 0);
}

void run();
