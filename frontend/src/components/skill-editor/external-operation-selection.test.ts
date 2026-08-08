import assert from "node:assert/strict";

import type { ExternalOperationCatalog } from "@/lib/api";
import defaultAgentConstants from "./__fixtures__/default-agent-constants.json";
import {
  bindingKey,
  catalogIsEmpty,
  describeBindingsForApply,
  externalOperationsRuntimeEligible,
  DEFAULT_AGENT_RUNTIME_ADAPTER,
  DEFAULT_AGENT_SKILL_ID,
  normalizeBindings,
  resolveBindings,
  toggleBinding,
  UNRESOLVED_OPERATION_MESSAGE,
} from "./external-operation-selection";

// --- the Default Agent identity is the host's, not a guess ------------------
// `backend/tests/unit/test_default_agent_constants_fixture.py` pins this same
// fixture to `app/services/default_agent_constants`, so the two sides cannot
// drift apart silently the way `default_agent/default_agent` once did.
assert.equal(DEFAULT_AGENT_SKILL_ID, "platform-default-agent-chat");
assert.equal(DEFAULT_AGENT_RUNTIME_ADAPTER, "default_chat_agent");
assert.equal(DEFAULT_AGENT_SKILL_ID, defaultAgentConstants.DEFAULT_AGENT_SKILL_ID);
assert.equal(DEFAULT_AGENT_RUNTIME_ADAPTER, defaultAgentConstants.DEFAULT_AGENT_RUNTIME_ADAPTER);

// --- runtime visibility boundary (connection freeze §4) ---------------------
const base = { executionProfile: "general_flexible", skillId: "s1", runtimeAdapter: "" };

// default runtime: eligible
assert.equal(externalOperationsRuntimeEligible({ ...base, runtimeMode: "default" }), true);
// deep_agent only with tool_runtime_v1
assert.equal(
  externalOperationsRuntimeEligible({ ...base, runtimeMode: "deep_agent", executionProtocol: "tool_runtime_v1" }),
  true,
);
// code_block_v1 deep agents never see the selector
assert.equal(
  externalOperationsRuntimeEligible({ ...base, runtimeMode: "deep_agent", executionProtocol: "code_block_v1" }),
  false,
);
assert.equal(externalOperationsRuntimeEligible({ ...base, runtimeMode: "deep_agent" }), false);
// workflow versions hold their bindings in the graph, not in skill_config
assert.equal(externalOperationsRuntimeEligible({ ...base, runtimeMode: "workflow" }), false);
// clinical methods
assert.equal(
  externalOperationsRuntimeEligible({ ...base, executionProfile: "medical_strict", runtimeMode: "default" }),
  false,
);
// Default Agent global substrate — by skill id and by runtime adapter
assert.equal(
  externalOperationsRuntimeEligible({ ...base, skillId: DEFAULT_AGENT_SKILL_ID, runtimeMode: "default" }),
  false,
);
assert.equal(
  externalOperationsRuntimeEligible({ ...base, runtimeAdapter: DEFAULT_AGENT_RUNTIME_ADAPTER, runtimeMode: "default" }),
  false,
);
// The literals the previous build guessed are ordinary skills; they must not be
// the thing that happens to make the exclusion look like it works.
assert.equal(
  externalOperationsRuntimeEligible({ ...base, skillId: "default_agent", runtimeMode: "default" }),
  true,
);

// --- binding normalization --------------------------------------------------
assert.deepEqual(normalizeBindings(null), []);
assert.deepEqual(
  normalizeBindings([
    { connection_id: "b", operation_id: "x" },
    { connection_id: "a", operation_id: "y" },
    { connection_id: "a", operation_id: "y" },
    { connection_id: "", operation_id: "z" },
    "nope",
  ]),
  [
    { connection_id: "a", operation_id: "y" },
    { connection_id: "b", operation_id: "x" },
  ],
);
assert.equal(bindingKey({ connection_id: "a", operation_id: "y" }), "a:y");

const afterAdd = toggleBinding([], { connection_id: "a", operation_id: "y" });
assert.deepEqual(afterAdd, [{ connection_id: "a", operation_id: "y" }]);
assert.deepEqual(toggleBinding(afterAdd, { connection_id: "a", operation_id: "y" }), []);

// --- preview copy -----------------------------------------------------------
const catalog: ExternalOperationCatalog = {
  schema_version: 1,
  connections: [
    {
      connection_id: "ticket_system",
      display_name: "院内工单系统",
      operations: [
        { operation_id: "create_ticket", display_name: "创建工单", effect: "write", request_fields: [], response_fields: [] },
      ],
    },
  ],
};

const resolved = resolveBindings(
  [
    { connection_id: "ticket_system", operation_id: "create_ticket" },
    { connection_id: "ticket_system", operation_id: "close_ticket" },
  ],
  catalog,
);
const preview = describeBindingsForApply(resolved);
assert.deepEqual(preview.lines, ["将使用：院内工单系统 > 创建工单"]);
assert.deepEqual(preview.unresolved, [UNRESOLVED_OPERATION_MESSAGE]);
assert.equal(preview.canApply, false, "an unresolved operation must block Apply");

const onlyResolved = describeBindingsForApply(
  resolveBindings([{ connection_id: "ticket_system", operation_id: "create_ticket" }], catalog),
);
assert.equal(onlyResolved.canApply, true);
// The preview must not leak the internal ids the binding is made of.
assert.ok(!onlyResolved.lines[0].includes("ticket_system"));
assert.ok(!onlyResolved.lines[0].includes("create_ticket"));

// A missing catalog resolves nothing and blocks Apply rather than assuming ok.
assert.equal(
  describeBindingsForApply(resolveBindings([{ connection_id: "a", operation_id: "b" }], null)).canApply,
  false,
);

assert.equal(catalogIsEmpty(null), true);
assert.equal(catalogIsEmpty({ schema_version: 1, connections: [] }), true);
assert.equal(catalogIsEmpty(catalog), false);

console.log("external operation selection tests passed");
