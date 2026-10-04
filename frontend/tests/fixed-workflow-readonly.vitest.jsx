import React from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import fixture from './fixed-workflow-readonly.fixture.json';
import baseCatalog from '../src/components/skill-editor/workflow-mode/v2/__fixtures__/workflow-v2-catalog.json';

const mocks = vi.hoisted(() => ({
  detail: vi.fn(), versions: vi.fn(), catalog: vi.fn(), draft: vi.fn(), readiness: vi.fn(),
  autosave: vi.fn(), publish: vi.fn(), graphProps: [], router: { replace: vi.fn() },
}));
vi.mock('next/navigation', () => ({
  useRouter: () => mocks.router,
  useSearchParams: () => new URLSearchParams('version_id=version-1'),
}));
vi.mock('@/lib/api', async (importOriginal) => ({
  ...await importOriginal(),
  getSkillDetail: mocks.detail, listSkillVersions: mocks.versions, getWorkflowV2NodeCatalog: mocks.catalog,
  getWorkflowV2Draft: mocks.draft, getWorkflowV2PublishReadiness: mocks.readiness,
  autosaveWorkflowV2Draft: mocks.autosave, publishSkillVersion: mocks.publish,
  getWorkflowV2ResourceCatalog: vi.fn().mockResolvedValue({}),
  getExternalOperationCatalog: vi.fn().mockResolvedValue({ connections: [] }),
}));
vi.mock('@/components/layout/header', () => ({ Header: () => null }));
vi.mock('@/components/layout/main', () => ({ Main: ({ children }) => <main>{children}</main> }));
// Only the browser graph transport is replaced. Production card rendering and
// the page's mode selection, timers and API write guards remain real.
vi.mock('@xyflow/react', () => ({
  ReactFlow: (props) => {
    mocks.graphProps.push(props);
    return <div data-testid="graph">
      {props.nodes.map((node) => {
        const Card = props.nodeTypes[node.type];
        return <div key={node.id} data-node-id={node.id} onClick={() => props.onNodeClick?.({}, node)}>
          <Card data={node.data} selected={node.selected} />
        </div>;
      })}
      {props.edges.map((edge) => <span key={edge.id} data-edge-id={edge.id} />)}
    </div>;
  },
  Handle: ({ isConnectable }) => <span data-handle-connectable={String(isConnectable)} />,
  Background: () => null, Controls: () => null,
  Position: { Top: 'top', Bottom: 'bottom' }, MarkerType: { ArrowClosed: 'closed' },
}));
vi.mock('@/components/skill-editor/workflow-mode/v2/WorkflowV2BusinessView', () => ({ default: () => <div>可编辑业务视图</div> }));
vi.mock('@/components/skill-editor/workflow-mode/v2/WorkflowV2ConversationDrawer', () => ({ default: () => <div>对话编辑器</div> }));
vi.mock('@/components/skill-editor/workflow-mode/v2/WorkflowV2Inspector', () => ({ default: () => <div>编辑面板</div> }));
vi.mock('@/components/skill-editor/workflow-mode/v2/WorkflowV2IterationDialog', () => ({ default: () => <div>迭代编辑器</div> }));
vi.mock('@/components/skill-editor/workflow-mode/v2/WorkflowV2PublishDialog', () => ({ default: () => <div>发布对话框</div> }));
vi.mock('@/components/skill-editor/workflow-mode/v2/WorkflowV2PublishSuccess', () => ({ default: () => null }));
vi.mock('@/components/skill-editor/workflow-mode/v2/WorkflowV2TestWorkbench', () => ({ default: () => <div>测试工作台</div> }));
import { GeneralWorkflowV2EditorPage } from '@/components/skill-editor/workflow-mode/v2/GeneralWorkflowV2EditorPage';
import { buildCatalogIndex, createWorkflowV2Starter } from '@/components/skill-editor/workflow-mode/v2/workflow-v2-definition';
import { workflowRequiresReadOnlyView } from '@/components/skill-editor/workflow-mode/v2/workflow-v2-renderers';

const rawCatalog = { ...baseCatalog, nodes: [...baseCatalog.nodes, ...fixture.fixedNodes] };
const catalog = buildCatalogIndex(rawCatalog);
beforeEach(() => {
  vi.clearAllMocks(); mocks.graphProps.length = 0;
  mocks.detail.mockResolvedValue({ skill_id: 'skill-1', skill_name: '合成固定流程' });
  mocks.catalog.mockResolvedValue(rawCatalog);
  mocks.draft.mockResolvedValue({ draft_etag_hash: 'etag' });
  mocks.readiness.mockResolvedValue({ publishable: true });
});
afterEach(() => { vi.useRealTimers(); cleanup(); });

async function open(definition, published = false) {
  mocks.versions.mockResolvedValue([{ skill_version_id: 'version-1', version_label: 'v1',
    is_published: published, compiled_dsl: definition }]);
  const mounted = render(<GeneralWorkflowV2EditorPage skillId="skill-1" />);
  await screen.findByText('这是固定流程，只能查看，不能修改');
  return mounted;
}
function collectNodes(graph) {
  return graph.nodes.flatMap((node) => [node, ...(node.config?.body ? collectNodes(node.config.body) : [])]);
}
function assertNoWriteSurface() {
  for (const text of ['用对话修改', '发布', '对话编辑器', '编辑面板', '迭代编辑器', '发布对话框', '测试工作台']) {
    expect(screen.queryByText(text)).toBeNull();
  }
  expect(screen.queryByRole('textbox')).toBeNull();
  for (const props of mocks.graphProps) {
    expect(props.nodesDraggable).toBe(false);
    expect(props.nodesConnectable).toBe(false);
    expect(props.edgesReconnectable).toBe(false);
    expect(props.deleteKeyCode).toBeNull();
    for (const key of ['onNodesChange', 'onEdgesChange', 'onNodeDragStop', 'onConnect', 'onReconnect', 'onNodesDelete', 'onEdgesDelete']) {
      expect(props[key]).toBeUndefined();
    }
    expect(props.nodes.every((node) => !node.draggable && !node.deletable && !node.connectable)).toBe(true);
    expect(props.edges.every((edge) => !edge.deletable && !edge.reconnectable)).toBe(true);
  }
  expect(mocks.autosave).not.toHaveBeenCalled();
  expect(mocks.publish).not.toHaveBeenCalled();
}

describe('fixed workflow read-only page', () => {
  it.each([false, true])('shows every real PPI node and edge, including iteration body (published=%s)', async (published) => {
    const before = JSON.stringify(fixture.ppi);
    const { container } = await open(fixture.ppi, published);
    expect(container.querySelectorAll('[data-node-id]').length).toBe(8);
    expect(container.querySelectorAll('[data-edge-id]').length).toBe(6);
    for (const node of collectNodes(fixture.ppi)) expect(container.querySelector(`[data-node-id="${node.id}"]`)).not.toBeNull();
    expect(screen.getByText('准备处方表')).toBeTruthy();
    expect(screen.getByText('核验处方初评')).toBeTruthy();
    expect(screen.getByText('确定性还原整张处方与供药天数。')).toBeTruthy();
    expect(screen.getByRole('link', { name: '前往运行页' }).getAttribute('href')).toBe('/skills/skill-1/run?version_id=version-1');
    fireEvent.click(container.querySelector('[data-node-id="prepare"]'));
    fireEvent.keyDown(document, { key: 'Delete' });
    vi.useFakeTimers();
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    assertNoWriteSurface();
    expect(JSON.stringify(fixture.ppi)).toBe(before);
  });
  it('shows the controlled encounter composition even though all its node types have inspectors', async () => {
    const { container } = await open(fixture.batch);
    expect(container.querySelectorAll('[data-node-id]').length).toBe(4);
    expect(container.querySelectorAll('[data-edge-id]').length).toBe(2);
    assertNoWriteSurface();
  });
  it('retains unknown types and their connections with the type label', async () => {
    const graph = createWorkflowV2Starter();
    graph.nodes[1].type = 'future_host_step';
    graph.nodes[1].label = '未来步骤';
    const { container } = await open(graph);
    expect(container.querySelectorAll('[data-node-id]').length).toBe(2);
    expect(container.querySelectorAll('[data-edge-id]').length).toBe(1);
    expect(screen.getByText('未来步骤')).toBeTruthy();
    expect(screen.getByText('只读 · future_host_step')).toBeTruthy();
    expect(screen.getByText('当前版本不支持编辑此步骤，仅供查看。')).toBeTruthy();
    assertNoWriteSurface();
  });
  it('uses the host selectability projection instead of a second fixed-only type list', async () => {
    mocks.catalog.mockResolvedValue({ ...rawCatalog,
      nodes: rawCatalog.nodes.map((node) => node.type === 'output' ? { ...node, selectable: false } : node) });
    await open(createWorkflowV2Starter());
    assertNoWriteSurface();
  });
  it('still opens an ordinary workflow for editing with fixed types elsewhere in the catalog', async () => {
    mocks.versions.mockResolvedValue([{ skill_version_id: 'version-1', version_label: 'v1', is_published: false,
      compiled_dsl: createWorkflowV2Starter() }]);
    render(<GeneralWorkflowV2EditorPage skillId="skill-1" />);
    await screen.findByText('可编辑业务视图');
    expect(screen.queryByTestId('workflow-v2-fixed-view')).toBeNull();
  });
  it('checks unknown nodes in the iteration body before editable normalization', () => {
    const graph = structuredClone(fixture.batch);
    graph.nodes[0].config.fields = [];
    graph.nodes[1].config.body.nodes[0].type = 'future_child_step';
    expect(workflowRequiresReadOnlyView(graph, catalog)).toBe(true);
    expect(workflowRequiresReadOnlyView(createWorkflowV2Starter(), catalog)).toBe(false);
  });
});
