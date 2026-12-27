import dagre from 'dagre';
import { Edge, MarkerType, Node } from '@xyflow/react';
import { isDecisive, noteFor, Step, Version } from './trace';

const NODE_WIDTH = 260;
const NODE_HEIGHT = 68;

export interface DagNodeData extends Record<string, unknown> {
  step: Step;
  note: string;
  isDecisive: boolean;
  isHorizontal: boolean;
  isSelected: boolean;
  isDevMode: boolean;
  onSelect: (spanId: string) => void;
}

export interface GraphLayout {
  isHorizontal: boolean;
  positions: Map<string, { x: number; y: number }>;
}

/**
 * Runs top to bottom, or left to right when many steps share a parent and a
 * vertical layout would be too wide to read. Independent of selection, so
 * clicking a step never moves the graph.
 */
export function layOutGraph(version: Version): GraphLayout {
  const vertical = arrange(version, 'TB');
  const { width = 0, height = 0 } = vertical.graph();
  const isHorizontal = width > height * 1.5;
  const graph = isHorizontal ? arrange(version, 'LR') : vertical;
  const positions = new Map(
    version.steps.map((step) => {
      const { x, y } = graph.node(step.span.id);
      return [step.span.id, { x: x - NODE_WIDTH / 2, y: y - NODE_HEIGHT / 2 }];
    }),
  );
  return { isHorizontal, positions };
}

function arrange(version: Version, rankdir: 'TB' | 'LR') {
  const graph = new dagre.graphlib.Graph();
  graph.setGraph({ rankdir, nodesep: rankdir === 'TB' ? 40 : 24, ranksep: 56 });
  graph.setDefaultEdgeLabel(() => ({}));
  version.steps.forEach((step) => graph.setNode(step.span.id, { width: NODE_WIDTH, height: NODE_HEIGHT }));
  version.steps.forEach((step) => step.parentId && graph.setEdge(step.parentId, step.span.id));
  version.links.forEach((link) => graph.setEdge(link.from, link.to));
  dagre.layout(graph);
  return graph;
}

export function toNodes(
  version: Version,
  { isHorizontal, positions }: GraphLayout,
  selectedId: string | null,
  isDevMode: boolean,
  onSelect: (spanId: string) => void,
): Node<DagNodeData>[] {
  return version.steps.map((step) => ({
    id: step.span.id,
    type: 'spanNode',
    position: positions.get(step.span.id)!,
    width: NODE_WIDTH,
    height: NODE_HEIGHT,
    data: { step, note: noteFor(step, version), isDecisive: isDecisive(step, version), isHorizontal, isDevMode, onSelect, isSelected: step.span.id === selectedId },
  }));
}

export function toEdges(version: Version): Edge[] {
  const byId = new Map(version.steps.map((step) => [step.span.id, step]));
  const edge = (from: string, to: string, isLink: boolean): Edge => {
    const isBad = byId.get(to)!.role === 'after' && byId.get(from)!.role !== null;
    const color = !isBad ? 'var(--soft)' : byId.get(to)!.tone === 'failure' ? 'var(--sunk)' : 'var(--amber)';
    return {
      id: `${isLink ? 'link' : 'parent'}-${from}-${to}`,
      source: from,
      target: to,
      type: 'smoothstep',
      style: { stroke: color, strokeWidth: isBad ? 4 : 1.5, strokeDasharray: isLink ? '5 4' : undefined },
      markerEnd: isBad ? undefined : { type: MarkerType.ArrowClosed, color },
    };
  };
  return [
    ...version.steps.filter((s) => s.parentId).map((s) => edge(s.parentId!, s.span.id, false)),
    ...version.links.map((l) => edge(l.from, l.to, true)),
  ];
}
