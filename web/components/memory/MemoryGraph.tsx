"use client";

/**
 * Memory Graph（§7.10 验收②）：L3 中心 → L2 中环 → L1 外环的同心圆环证据链图。
 *
 * - 圆环布局（lib/memory-graph.ts 的纯函数）把「层次」直接画出来：L3 画像在中心、
 *   L2 事实围成中环、展开后的 L1 事件在外环；每个节点带短标签胶囊（完整正文在
 *   tooltip 与下方清单里）。
 * - 按住画布拖动可 3D 自由旋转（lib/graph-3d.ts 的旋转矩阵 + 正交投影）：左右绕
 *   Y 轴、上下绕 X 轴，任意倾斜翻转看圆环的立体视角；标签保持水平、近大远小淡出；
 *   拖动结束后的那次 click 会被拦掉，不误触节点展开。
 * - 颜色只表达「层」（四个主题各有一组经 dataviz 校验的分类色，见 globals.css
 *   的 --graph-l*）；断链节点用状态色 danger + 虚线描边 + 标签，不单靠颜色。
 * - 画布外给一份「节点清单」：同样的点击展开语义，兼作无障碍表视图与 E2E 锚点。
 * - 只有 L2/L3 条目（mem-…）可展开（后端 entry 参数只认这个形状）。
 * - 卡片外壳（标题/模式切换/返回按钮）在 GraphCard，本组件只画证据链本体。
 */

import { useMemo, useState } from "react";
import { Loader2, RotateCcw } from "lucide-react";
import { useI18n } from "@/hooks/useI18n";
import { useRingRotation } from "@/hooks/useRingRotation";
import { labelPill } from "@/lib/graph-labels";
import { projectGraph3D } from "@/lib/graph-3d";
import { layerLabelKey, previewText } from "@/lib/memory";
import { layoutGraph } from "@/lib/memory-graph";
import type { MemoryGraphNode, MemoryGraphPayload } from "@/types/api";

interface Props {
  payload: MemoryGraphPayload | undefined;
  isLoading: boolean;
  error: string | null;
  rootId: string | null;
  onExpand: (id: string) => void;
}

const LAYER_FILL: Record<string, string> = {
  l3: "var(--graph-l3)",
  l2: "var(--graph-l2)",
  l1: "var(--graph-l1)",
};

function isExpandable(node: MemoryGraphNode): boolean {
  return !node.broken && (node.layer === "l2" || node.layer === "l3") && node.id.startsWith("mem-");
}

export default function MemoryGraph({ payload, isLoading, error, rootId, onExpand }: Props) {
  const { t } = useI18n();
  const [hovered, setHovered] = useState<string | null>(null);

  const baseLayout = useMemo(() => {
    const nodes = payload?.nodes ?? [];
    // 节点多时把标签截短一点，圆环上相邻标签才不会撞在一起
    const labelLimit = nodes.length > 12 ? 7 : nodes.length > 8 ? 9 : 14;
    return layoutGraph(nodes, payload?.edges ?? [], { labelLimit });
  }, [payload]);
  const rotation = useRingRotation();
  const projected = useMemo(
    () => projectGraph3D(baseLayout, rotation.rotation),
    [baseLayout, rotation.rotation]
  );

  return (
    <div>
      {/* 图例：颜色 + 文字双通道（≥2 系列必须有图例） */}
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
        {(["l3", "l2", "l1"] as const).map((layer) => (
          <span key={layer} className="inline-flex items-center gap-1.5">
            <span
              aria-hidden
              className="inline-block size-2.5 rounded-full"
              style={{ background: LAYER_FILL[layer] }}
            />
            {t(layerLabelKey(layer))}
          </span>
        ))}
        <span className="inline-flex items-center gap-1.5">
          <span
            aria-hidden
            className="inline-block size-2.5 rounded-full border border-dashed border-danger bg-surface"
          />
          {t("memory.graphBroken")}
        </span>
      </div>

      {isLoading ? (
        <div className="flex justify-center py-16">
          <Loader2 className="h-4 w-4 animate-spin text-muted" />
        </div>
      ) : error ? (
        <p className="py-8 text-center text-sm text-danger">{error}</p>
      ) : projected.nodes.length === 0 ? (
        <p className="py-12 text-center text-sm text-muted">{t("memory.graphEmpty")}</p>
      ) : (
        <div className="relative mt-3 overflow-hidden rounded-2xl border border-border/60 bg-background/40 p-2">
          <svg
            {...rotation.svgProps}
            data-testid="memory-graph-svg"
            viewBox={`0 0 ${projected.width} ${projected.height}`}
            role="img"
            aria-label={t("memory.graphTitle")}
            style={{ touchAction: "pan-y" }}
            className={`h-[380px] w-full select-none sm:h-[480px] ${
              rotation.dragging ? "cursor-grabbing" : "cursor-grab"
            }`}
          >
            {/* 圆环辅助线（随 3D 旋转投影成椭圆/直线） */}
            {projected.rings.map((ring) => (
              <path
                key={ring.layer}
                d={ring.path}
                fill="none"
                style={{ stroke: "var(--border)" }}
                strokeWidth={1}
                strokeDasharray="3 5"
                opacity={0.7}
              />
            ))}

            <g>
              {projected.edges.map((edge) => {
                const active =
                  hovered !== null && (edge.source === hovered || edge.target === hovered);
                return (
                  <line
                    key={`${edge.source}->${edge.target}`}
                    x1={edge.x1}
                    y1={edge.y1}
                    x2={edge.x2}
                    y2={edge.y2}
                    style={{ stroke: active ? "var(--primary)" : "var(--border)" }}
                    strokeWidth={active ? 2.5 : 1.5}
                    opacity={hovered !== null && !active ? 0.4 : 1}
                  />
                );
              })}
            </g>

            {projected.nodes.map((item) => {
              const node = item.node;
              const expandable = isExpandable(node);
              const isRoot = node.id === rootId;
              const isHovered = hovered === node.id;
              const pill = labelPill(item);
              return (
                <g
                  key={node.id}
                  data-testid="graph-node"
                  data-id={node.id}
                  data-layer={node.layer}
                  data-broken={node.broken ? "true" : "false"}
                  onClick={expandable ? () => onExpand(node.id) : undefined}
                  onMouseEnter={() => setHovered(node.id)}
                  onMouseLeave={() => setHovered(null)}
                  opacity={isHovered || isRoot ? 1 : item.opacity}
                  className={expandable ? "cursor-pointer" : undefined}
                >
                  <title>{node.text}</title>
                  {isRoot && (
                    <circle
                      cx={item.x}
                      cy={item.y}
                      r={item.r + 5}
                      fill="none"
                      style={{ stroke: "var(--primary)" }}
                      strokeWidth={2}
                    />
                  )}
                  <circle
                    cx={item.x}
                    cy={item.y}
                    r={item.r}
                    style={{
                      fill: node.broken ? "var(--surface)" : LAYER_FILL[node.layer],
                      stroke: node.broken
                        ? "var(--danger)"
                        : isHovered
                          ? "var(--primary)"
                          : "var(--surface)",
                    }}
                    strokeWidth={2}
                    strokeDasharray={node.broken ? "3 3" : undefined}
                  />
                  <rect
                    x={pill.x}
                    y={pill.y}
                    width={pill.width}
                    height={pill.height}
                    rx={pill.height / 2}
                    fill="var(--surface)"
                    stroke={isHovered || isRoot ? "var(--primary)" : "var(--border)"}
                    strokeWidth={0.8}
                    opacity={0.94}
                  />
                  <text
                    x={item.labelX}
                    y={item.labelY}
                    textAnchor={item.labelAnchor}
                    fontSize={11}
                    fontWeight={isHovered || isRoot ? 600 : 400}
                    style={{ fill: "var(--foreground)" }}
                  >
                    {item.label}
                  </text>
                </g>
              );
            })}
          </svg>
          {rotation.isRotated && (
            <button
              type="button"
              data-testid="graph-reset-rotation"
              onClick={rotation.reset}
              className="absolute right-3 top-3 inline-flex items-center gap-1 rounded-lg border border-border bg-surface/90 px-2 py-1 text-[11px] text-muted shadow-sm transition-colors hover:bg-accent hover:text-foreground"
            >
              <RotateCcw className="h-3 w-3" />
              {t("memory.graphResetRotation")}
            </button>
          )}
        </div>
      )}

      {/* 节点清单：与图同一份数据、同一套点击语义（表视图 / 无障碍 / E2E 锚点） */}
      {baseLayout.nodes.length > 0 && (
        <ul
          data-testid="graph-node-list"
          className="mt-4 max-h-64 space-y-1.5 overflow-y-auto pr-1"
        >
          {payload?.nodes.map((node) => {
            const expandable = isExpandable(node);
            return (
              <li key={node.id}>
                <button
                  type="button"
                  data-testid="graph-node-row"
                  data-id={node.id}
                  data-layer={node.layer}
                  disabled={!expandable}
                  onClick={() => onExpand(node.id)}
                  className={`flex w-full items-start gap-2.5 rounded-xl border px-3 py-2 text-left text-xs transition-colors ${
                    expandable
                      ? "border-border/60 bg-background/30 hover:border-primary/30 hover:bg-accent/50"
                      : "border-transparent"
                  } disabled:cursor-default`}
                >
                  <span
                    aria-hidden
                    className="mt-1 inline-block size-2.5 shrink-0 rounded-full"
                    style={
                      node.broken
                        ? { border: "1px dashed var(--danger)" }
                        : { background: LAYER_FILL[node.layer] }
                    }
                  />
                  <span className="mt-0.5 shrink-0 rounded bg-accent/70 px-1.5 py-0.5 text-[10px] text-muted">
                    {t(layerLabelKey(node.layer))}
                  </span>
                  <span className="min-w-0 flex-1 break-words leading-relaxed">
                    {previewText(node.text, 110)}
                    {node.broken && (
                      <span className="ml-1 text-danger">{t("memory.graphBroken")}</span>
                    )}
                  </span>
                  {node.date && (
                    <span className="mt-0.5 shrink-0 tabular-nums text-[10px] text-muted">
                      {node.date}
                    </span>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
