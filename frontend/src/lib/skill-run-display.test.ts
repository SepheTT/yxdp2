import assert from "node:assert/strict";
import { getSkillRunDisplaySubtitle, getSkillRunDisplayTitle } from "./skill-run-display";
import type { ReviewListItem } from "./api";

function item(overrides: Partial<ReviewListItem>): ReviewListItem {
  return {
    run_id: "run-1",
    runner_scope: "general",
    case_name: "领域调研助手",
    patient_id_masked: "domain_research_agent_task_tools_pilot",
    review_types: [],
    status: "success",
    final_outcome: "",
    created_at: "2026-06-28T00:00:00Z",
    operator: "user-1",
    ...overrides,
  };
}

assert.equal(
  getSkillRunDisplayTitle(item({ display_title: "领域调研助手" })),
  "领域调研助手",
);
assert.equal(
  getSkillRunDisplaySubtitle(item({ display_subtitle: "能力运行" })),
  "能力运行",
);
assert.equal(
  getSkillRunDisplaySubtitle(item({ display_subtitle: null })),
  "能力运行",
);
assert.equal(
  getSkillRunDisplayTitle(item({
    case_name: "domain_research_agent_task_tools_pilot",
    display_title: null,
    skill_name: null,
  })),
  "能力运行",
);
assert.equal(
  getSkillRunDisplaySubtitle(item({
    runner_scope: "case",
    patient_id_masked: "P-1",
    display_subtitle: null,
  })),
  "P-1",
);
