import { useMemo, useRef } from "react";
import type { LandscapeMapData, MapPaperNode } from "../types";

interface LandscapeMapProps {
  data: LandscapeMapData;
  primaryColor: string;
  selectedIds: string[];
  activePaperId?: string | null;
  onTogglePaper: (paper: MapPaperNode) => void;
  onToggleBranch: (branchId: string) => void;
  onInspectPaper: (paper: MapPaperNode) => void;
  svgRefExternal?: React.MutableRefObject<SVGSVGElement | null>;
}

function wrapTopic(topic: string, maxChars = 8): string[] {
  const clean = topic.trim();
  if (clean.length <= maxChars) return [clean];
  if (clean.length <= maxChars * 2) return [clean.slice(0, maxChars), clean.slice(maxChars)];
  return [clean.slice(0, maxChars), clean.slice(maxChars, maxChars * 2 - 1) + "…"];
}

function truncateText(text: string, maxLen: number): string {
  if (text.length <= maxLen) return text;
  return text.slice(0, maxLen - 1) + "…";
}

function curvePath(x1: number, y1: number, x2: number, y2: number): string {
  const mx = (x1 + x2) / 2;
  return `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`;
}

export function exportSvgElement(svgEl: SVGSVGElement | null, filename = "research_landscape_map.svg"): void {
  if (!svgEl) return;
  const clone = svgEl.cloneNode(true) as SVGSVGElement;
  clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  const serialized = new XMLSerializer().serializeToString(clone);
  const blob = new Blob([serialized], { type: "image/svg+xml;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function exportSvgAsPng(svgEl: SVGSVGElement | null, filename = "research_landscape_map.png", scale = 2): void {
  if (!svgEl) return;
  const vb = svgEl.viewBox.baseVal;
  const w = vb && vb.width ? vb.width : 1220;
  const h = vb && vb.height ? vb.height : 720;
  const clone = svgEl.cloneNode(true) as SVGSVGElement;
  clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  clone.setAttribute("width", String(w));
  clone.setAttribute("height", String(h));
  const serialized = new XMLSerializer().serializeToString(clone);
  const svgBlob = new Blob([serialized], { type: "image/svg+xml;charset=utf-8" });
  const url = URL.createObjectURL(svgBlob);

  const img = new Image();
  img.onload = () => {
    const canvas = document.createElement("canvas");
    canvas.width = w * scale;
    canvas.height = h * scale;
    const ctx = canvas.getContext("2d");
    if (ctx) {
      ctx.fillStyle = "#FFFFFF";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      const pngUrl = canvas.toDataURL("image/png");
      const a = document.createElement("a");
      a.href = pngUrl;
      a.download = filename;
      a.click();
    }
    URL.revokeObjectURL(url);
  };
  img.src = url;
}

export default function LandscapeMap({
  data,
  primaryColor,
  selectedIds,
  activePaperId,
  onTogglePaper,
  onToggleBranch,
  onInspectPaper,
  svgRefExternal,
}: LandscapeMapProps) {
  const internalRef = useRef<SVGSVGElement | null>(null);
  const svgRef = svgRefExternal || internalRef;
  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);
  const primary = primaryColor || "#0F4C81";
  const fontFamily = '"Microsoft YaHei", "PingFang SC", sans-serif';

  const layout = useMemo(() => {
    const CENTER_X = 32;
    const CENTER_W = 194;
    const CENTER_H = 74;
    const BR_X = 290;
    const BR_W = 248;
    const BR_H = 58;
    const LEAF_X = 602;
    const LEAF_W = 472;
    const LEAF_H = 38;
    const LEAF_GAP = 46;
    const BLOCK_GAP = 28;
    const PAD_Y = 38;

    let cursor = PAD_Y;
    const paperCoords = new Map<string, { x: number; y: number }>();
    const branchLayouts = data.branches.map((br) => {
      const count = Math.max(1, br.papers.length);
      const start = cursor;
      const leavesY: number[] = [];
      for (let i = 0; i < count; i += 1) {
        const cy = cursor + LEAF_H / 2;
        leavesY.push(cy);
        if (br.papers[i]) {
          paperCoords.set(br.papers[i].id, { x: LEAF_X + LEAF_W, y: cy });
        }
        cursor += LEAF_GAP;
      }
      const midY = (leavesY[0] + leavesY[leavesY.length - 1]) / 2;
      cursor += BLOCK_GAP;
      return { br, midY, leavesY, start };
    });

    const totalH = Math.max(460, cursor - BLOCK_GAP + PAD_Y);
    const hasLinks = data.links.length > 0;
    const totalW = hasLinks ? 1240 : 1120;
    const centerY = totalH / 2;

    return {
      CENTER_X,
      CENTER_W,
      CENTER_H,
      BR_X,
      BR_W,
      BR_H,
      LEAF_X,
      LEAF_W,
      LEAF_H,
      totalW,
      totalH,
      centerY,
      branchLayouts,
      paperCoords,
    };
  }, [data]);

  const topicLines = wrapTopic(data.topic, 9);

  return (
    <div style={{ width: "100%", overflowX: "auto", background: "#FFFFFF", border: "1px solid #E2E8F0", borderRadius: 8 }}>
      <svg
        ref={svgRef}
        viewBox={`0 0 ${layout.totalW} ${layout.totalH}`}
        width="100%"
        style={{ display: "block", minWidth: 960, fontFamily }}
      >
        <rect x={0} y={0} width={layout.totalW} height={layout.totalH} fill="#FFFFFF" />

        {/* Connectors: Center -> Branches */}
        {layout.branchLayouts.map(({ br, midY }) => (
          <path
            key={`cb-${br.id}`}
            d={curvePath(layout.CENTER_X + layout.CENTER_W, layout.centerY, layout.BR_X, midY)}
            fill="none"
            stroke="#CBD5E1"
            strokeWidth={1.6}
          />
        ))}

        {/* Connectors: Branches -> Papers */}
        {layout.branchLayouts.map(({ br, midY, leavesY }) =>
          br.papers.map((p, idx) => (
            <path
              key={`bp-${br.id}-${p.id}`}
              d={curvePath(layout.BR_X + layout.BR_W, midY, layout.LEAF_X, leavesY[idx])}
              fill="none"
              stroke="#CBD5E1"
              strokeWidth={1.2}
            />
          ))
        )}

        {/* Cross-branch citation links */}
        {data.links.map((lk, idx) => {
          const p1 = layout.paperCoords.get(lk.source_paper_id);
          const p2 = layout.paperCoords.get(lk.target_paper_id);
          if (!p1 || !p2) return null;
          const x = layout.LEAF_X + layout.LEAF_W;
          const bulge = 46 + (idx % 4) * 28;
          const midY = (p1.y + p2.y) / 2;
          return (
            <g key={`lk-${idx}`}>
              <path
                d={`M${x},${p1.y} C${x + bulge},${p1.y} ${x + bulge},${p2.y} ${x},${p2.y}`}
                fill="none"
                stroke="#0284C7"
                strokeWidth={1.3}
                strokeDasharray="5 4"
              />
              <text x={x + bulge * 0.78 + 4} y={midY + 4} fontSize={11.5} fill="#0284C7" fontFamily={fontFamily}>
                {lk.label}
              </text>
            </g>
          );
        })}

        {/* Center Node */}
        <g>
          <rect
            x={layout.CENTER_X}
            y={layout.centerY - layout.CENTER_H / 2}
            width={layout.CENTER_W}
            height={layout.CENTER_H}
            rx={10}
            fill={primary}
          />
          {topicLines.length === 1 ? (
            <text
              x={layout.CENTER_X + layout.CENTER_W / 2}
              y={layout.centerY + 5}
              textAnchor="middle"
              fontSize={15}
              fontWeight={700}
              fill="#FFFFFF"
              fontFamily={fontFamily}
            >
              {topicLines[0]}
            </text>
          ) : (
            topicLines.map((ln, i) => (
              <text
                key={i}
                x={layout.CENTER_X + layout.CENTER_W / 2}
                y={layout.centerY - 6 + i * 21}
                textAnchor="middle"
                fontSize={14.5}
                fontWeight={700}
                fill="#FFFFFF"
                fontFamily={fontFamily}
              >
                {ln}
              </text>
            ))
          )}
        </g>

        {/* Branches & Paper Leaves */}
        {layout.branchLayouts.map(({ br, midY, leavesY }) => {
          const allSelected = br.papers.length > 0 && br.papers.every((p) => selectedSet.has(p.id));
          const someSelected = br.papers.some((p) => selectedSet.has(p.id));
          const brBorder = allSelected ? primary : someSelected ? "#64748B" : "#CBD5E1";
          return (
            <g key={`grp-${br.id}`}>
              <g
                onClick={() => onToggleBranch(br.id)}
                style={{ cursor: "pointer" }}
              >
                <rect
                  x={layout.BR_X}
                  y={midY - layout.BR_H / 2}
                  width={layout.BR_W}
                  height={layout.BR_H}
                  rx={8}
                  fill={allSelected ? "#F1F5F9" : "#FFFFFF"}
                  stroke={brBorder}
                  strokeWidth={allSelected ? 2 : 1.2}
                />
                <rect
                  x={layout.BR_X}
                  y={midY - layout.BR_H / 2}
                  width={5}
                  height={layout.BR_H}
                  rx={2}
                  fill={primary}
                />
                <text
                  x={layout.BR_X + 16}
                  y={midY - 5}
                  fontSize={14}
                  fontWeight={700}
                  fill="#1E293B"
                  fontFamily={fontFamily}
                >
                  {truncateText(br.name, 13)}
                </text>
                <text
                  x={layout.BR_X + 16}
                  y={midY + 15}
                  fontSize={12}
                  fill="#B45309"
                  fontFamily={fontFamily}
                >
                  {truncateText(br.gap_note, 17)}
                </text>
              </g>

              {br.papers.length === 0 ? (
                <text
                  x={layout.LEAF_X + 12}
                  y={midY + 4}
                  fontSize={12.5}
                  fill="#94A3B8"
                  fontFamily={fontFamily}
                >
                  未检索到符合条件的论文
                </text>
              ) : (
                br.papers.map((p, idx) => {
                  const cy = leavesY[idx];
                  const isSel = selectedSet.has(p.id);
                  const isActive = activePaperId === p.id;
                  const metaParts = [
                    p.year ? String(p.year) : "-",
                    p.cas_tier || "未分级",
                    `被引 ${p.citation_count ?? 0}`,
                  ];
                  const metaColor =
                    p.cas_tier === "预印本"
                      ? "#B45309"
                      : p.cas_tier && p.cas_tier.includes("1区")
                        ? "#15803D"
                        : "#64748B";
                  return (
                    <g
                      key={p.id}
                      onClick={() => {
                        onTogglePaper(p);
                        onInspectPaper(p);
                      }}
                      style={{ cursor: "pointer" }}
                    >
                      <rect
                        x={layout.LEAF_X}
                        y={cy - layout.LEAF_H / 2}
                        width={layout.LEAF_W}
                        height={layout.LEAF_H}
                        rx={6}
                        fill={isSel ? "#EEF2FF" : "#FFFFFF"}
                        stroke={isActive ? primary : isSel ? primary : "#CBD5E1"}
                        strokeWidth={isActive ? 2 : isSel ? 1.6 : 1}
                      />
                      <text
                        x={layout.LEAF_X + 13}
                        y={cy + 4.5}
                        fontSize={13}
                        fontWeight={700}
                        fill={isSel ? primary : "#94A3B8"}
                        fontFamily={fontFamily}
                      >
                        {isSel ? "✓" : "○"}
                      </text>
                      <text
                        x={layout.LEAF_X + 30}
                        y={cy + 4.5}
                        fontSize={13}
                        fontWeight={isSel ? 600 : 400}
                        fill="#1E293B"
                        fontFamily={fontFamily}
                      >
                        {truncateText(p.short_title || p.title, 18)}
                      </text>
                      <text
                        x={layout.LEAF_X + layout.LEAF_W - 12}
                        y={cy + 4.5}
                        fontSize={12}
                        textAnchor="end"
                        fill={metaColor}
                        fontFamily={fontFamily}
                      >
                        {metaParts.join(" · ")}
                      </text>
                    </g>
                  );
                })
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}
