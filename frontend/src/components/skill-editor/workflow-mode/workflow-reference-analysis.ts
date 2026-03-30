import {
  extractWorkflowTemplateReferences,
  type WorkflowConditionDraft,
  type WorkflowStepDraft,
} from "./workflow-definition";

export type WorkflowReferenceConsumer = {
  consumerNodeId: string;
  consumerLabel: string;
  tokens: string[];
};

export type WorkflowReferenceAnalysis = {
  advancedReferenceCountByNodeId: Record<string, number>;
  directNodeConsumersByNodeId: Record<string, WorkflowReferenceConsumer[]>;
  outputKeyConsumersByOutputKey: Record<string, WorkflowReferenceConsumer[]>;
};

function addConsumer(
  target: Record<string, WorkflowReferenceConsumer[]>,
  key: string,
  consumerNodeId: string,
  consumerLabel: string,
  token: string,
) {
  const current = target[key] ?? [];
  const existing = current.find((item) => item.consumerNodeId === consumerNodeId);
  if (existing) {
    if (!existing.tokens.includes(token)) {
      existing.tokens.push(token);
    }
    target[key] = [...current];
    return;
  }
  target[key] = [
    ...current,
    {
      consumerNodeId,
      consumerLabel,
      tokens: [token],
    },
  ];
}

function getStepLabel(branch: "main" | "yes" | "no", index: number): string {
  if (branch === "main") {
    return `主流程 Step ${index + 1}`;
  }
  return `${branch === "yes" ? "YES" : "NO"} ${index + 1}`;
}

function registerStepReferences(
  step: WorkflowStepDraft,
  label: string,
  upstreamNodeId: string | null,
  analysis: WorkflowReferenceAnalysis,
) {
  const references = step.inputMode === "template"
    ? extractWorkflowTemplateReferences(step.inputTemplate)
    : [];
  const advancedReferences = references.filter((reference) => reference.kind !== "prev_output" && reference.kind !== "invalid");
  const hasPrevOutputDependency = step.inputMode === "prev_output"
    || references.some((reference) => reference.kind === "prev_output");

  analysis.advancedReferenceCountByNodeId[step.nodeId] = advancedReferences.length;

  if (hasPrevOutputDependency && upstreamNodeId) {
    addConsumer(
      analysis.directNodeConsumersByNodeId,
      upstreamNodeId,
      step.nodeId,
      label,
      "{{prev_output}}",
    );
  }

  advancedReferences.forEach((reference) => {
    if (reference.kind === "step" || reference.kind === "step_json") {
      addConsumer(
        analysis.directNodeConsumersByNodeId,
        reference.nodeId,
        step.nodeId,
        label,
        reference.token,
      );
      return;
    }

    if (reference.kind === "var" || reference.kind === "var_json") {
      addConsumer(
        analysis.outputKeyConsumersByOutputKey,
        reference.outputKey,
        step.nodeId,
        label,
        reference.token,
      );
    }
  });
}

export function analyzeWorkflowReferenceUsage(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
): WorkflowReferenceAnalysis {
  const analysis: WorkflowReferenceAnalysis = {
    advancedReferenceCountByNodeId: {},
    directNodeConsumersByNodeId: {},
    outputKeyConsumersByOutputKey: {},
  };

  steps.forEach((step, index) => {
    const upstreamNodeId = index > 0 ? steps[index - 1]?.nodeId ?? null : "start_1";
    registerStepReferences(step, getStepLabel("main", index), upstreamNodeId, analysis);
  });

  if (!condition) {
    return analysis;
  }

  condition.yesSteps.forEach((step, index) => {
    const upstreamNodeId = index > 0
      ? condition.yesSteps[index - 1]?.nodeId ?? null
      : steps[steps.length - 1]?.nodeId ?? "start_1";
    registerStepReferences(step, getStepLabel("yes", index), upstreamNodeId, analysis);
  });
  condition.noSteps.forEach((step, index) => {
    const upstreamNodeId = index > 0
      ? condition.noSteps[index - 1]?.nodeId ?? null
      : steps[steps.length - 1]?.nodeId ?? "start_1";
    registerStepReferences(step, getStepLabel("no", index), upstreamNodeId, analysis);
  });

  return analysis;
}

export function mergeStepReferenceConsumers(
  step: WorkflowStepDraft,
  analysis: WorkflowReferenceAnalysis,
): WorkflowReferenceConsumer[] {
  const merged = new Map<string, WorkflowReferenceConsumer>();
  const directConsumers = analysis.directNodeConsumersByNodeId[step.nodeId] ?? [];
  const variableConsumers = step.outputKey.trim()
    ? analysis.outputKeyConsumersByOutputKey[step.outputKey.trim()] ?? []
    : [];

  [...directConsumers, ...variableConsumers].forEach((consumer) => {
    const existing = merged.get(consumer.consumerNodeId);
    if (existing) {
      consumer.tokens.forEach((token) => {
        if (!existing.tokens.includes(token)) {
          existing.tokens.push(token);
        }
      });
      return;
    }
    merged.set(consumer.consumerNodeId, {
      consumerNodeId: consumer.consumerNodeId,
      consumerLabel: consumer.consumerLabel,
      tokens: [...consumer.tokens],
    });
  });

  return [...merged.values()];
}
