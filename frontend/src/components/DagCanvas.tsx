import React, { useMemo } from 'react';
import { Controls, ReactFlow } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { layOutGraph, toEdges, toNodes } from '../utils/dagTransform';
import { Version } from '../utils/trace';
import { SpanNode } from './SpanNode';

interface DagCanvasProps {
  version: Version;
  selectedId: string | null;
  isDevMode: boolean;
  onSelect: (spanId: string) => void;
}

const nodeTypes = { spanNode: SpanNode };

/** The run as a graph: which step fed which. */
const DagCanvas: React.FC<DagCanvasProps> = ({ version, selectedId, isDevMode, onSelect }) => {
  const layout = useMemo(() => layOutGraph(version), [version]);
  const edges = useMemo(() => toEdges(version), [version]);
  const nodes = useMemo(
    () => toNodes(version, layout, selectedId, isDevMode, onSelect),
    [version, layout, selectedId, isDevMode, onSelect],
  );

  return (
    <div className="flex h-full min-h-[420px] flex-col">
      <div className="min-h-0 flex-1 bg-water-light">
        <ReactFlow
          key={version.id}
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          nodesDraggable={false}
          nodesConnectable={false}
          nodesFocusable={false}
          edgesFocusable={false}
          fitView
          // A long run would shrink to specks, so open it on the selected step instead.
          fitViewOptions={{
            maxZoom: version.steps.length > 25 ? 0.8 : 1,
            padding: 0.15,
            nodes: version.steps.length > 25 && selectedId ? [{ id: selectedId }] : undefined,
          }}
          minZoom={0.05}
          maxZoom={1.5}
        >
          <Controls showInteractive={false} fitViewOptions={{ maxZoom: 1, padding: 0.1 }} position="bottom-left" />
        </ReactFlow>
      </div>
      {version.links.length > 0 && (
        <p className="pt-3 text-small text-ink-soft">Solid lines show which step started which. Dashed lines show data passed between steps.</p>
      )}
    </div>
  );
};

export default DagCanvas;
