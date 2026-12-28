import { useEffect, useMemo, useRef, useState } from "react";
import {
  CheckCircleOutlined,
  CompassOutlined,
  CopyOutlined,
  DeleteOutlined,
  DownloadOutlined,
  FileImageOutlined,
  FilePptOutlined,
  FileTextOutlined,
  HistoryOutlined,
  PlayCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
} from "@ant-design/icons";
import {
  Alert,
  Button,
  Card,
  Empty,
  Input,
  InputNumber,
  message,
  Modal,
  Progress,
  Segmented,
  Select,
  Space,
  Switch,
  Tag,
  Typography,
} from "antd";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type {
  InstitutionConfig,
  LLMConfig,
  MapPaperNode,
  ResearchMode,
  ResearchRun,
  ResearchRunSummary,
  SubQueryPlan,
} from "../types";
import LandscapeMap, { exportSvgAsPng, exportSvgElement } from "./LandscapeMap";

const { Title, Text } = Typography;

interface ResearchPanelProps {
  llmCfg: LLMConfig;
  institution: InstitutionConfig;
  onOpenSettings: (tab: "llm" | "institution") => void;
}

function pickGreeting(): string {
  const hr = new Date().getHours();
  if (hr >= 22 || hr < 5) return "这么晚还在查文献，输入方向即可开始。";
  if (hr < 12) return "早安，今天离毕业又近了 0.01%。";
  if (hr < 18) return "下午好，如果实验暂时没出结果，可以先看看文献。";
  return "晚上好，白天的实验辛苦了，查文献的体力活现在归我。";
}

export default function ResearchPanel({ llmCfg, institution, onOpenSettings }: ResearchPanelProps) {
  const [msgApi, contextHolder] = message.useMessage();
  const greeting = useMemo(() => pickGreeting(), []);
  const svgRef = useRef<SVGSVGElement | null>(null);

  const [topicInput, setTopicInput] = useState("");
  const [mode, setMode] = useState<ResearchMode>("fast");
  const [yearFrom, setYearFrom] = useState<number>(2024);
  const [yearTo, setYearTo] = useState<number>(2026);
  const [planning, setPlanning] = useState(false);

  const [runsHistory, setRunsHistory] = useState<ResearchRunSummary[]>([]);
  const [run, setRun] = useState<ResearchRun | null>(null);
  const [draftQueries, setDraftQueries] = useState<SubQueryPlan[]>([]);

  const [building, setBuilding] = useState(false);
  const [progressPct, setProgressPct] = useState(0);
  const [warnings, setWarnings] = useState<string[]>([]);

  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [activePaper, setActivePaper] = useState<MapPaperNode | null>(null);

  const [reviewModalOpen, setReviewModalOpen] = useState(false);
  const [reviewMarkdown, setReviewMarkdown] = useState("");
  const [citationModalOpen, setCitationModalOpen] = useState(false);
  const [citationText, setCitationText] = useState("");
  const [citationLabel, setCitationLabel] = useState("GB/T 7714-2015");
  const [pptModalOpen, setPptModalOpen] = useState(false);
  const [pptFilename, setPptFilename] = useState("research_landscape_report.pptx");
  const [deliverBusy, setDeliverBusy] = useState<string | null>(null);
  const [lastPptx, setLastPptx] = useState<{ download_url: string; slide_count: number; filename: string } | null>(null);

  const loadHistory = async () => {
    try {
      const res = await fetch("/api/research/runs");
      const data = await res.json();
      if (Array.isArray(data.runs)) setRunsHistory(data.runs);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    loadHistory();
  }, []);

  const handlePlan = async () => {
    const t = topicInput.trim();
    if (!t) {
      msgApi.warning("请先输入研究方向");
      return;
    }
    setPlanning(true);
    try {
      const res = await fetch("/api/research/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ topic: t, mode, year_from: yearFrom, year_to: yearTo, llm: llmCfg }),
      });
      const data = await res.json();
      if (!res.ok || !data.run) {
        msgApi.error(data.error || "规划失败");
        return;
      }
      setRun(data.run);
      setDraftQueries(data.run.queries || []);
      setSelectedIds([]);
      setActivePaper(null);
      setWarnings([]);
      loadHistory();
    } catch (e) {
      msgApi.error(String(e));
    } finally {
      setPlanning(false);
    }
  };

  const handleOpenRun = async (runId: string) => {
    try {
      const res = await fetch(`/api/research/${runId}`);
      const data = await res.json();
      if (res.ok && data.run) {
        setRun(data.run);
        setTopicInput(data.run.topic);
        setMode(data.run.mode);
        setYearFrom(data.run.year_from);
        setYearTo(data.run.year_to);
        setDraftQueries(data.run.queries || []);
        setSelectedIds(data.run.selected_paper_ids || []);
        setWarnings(data.run.warnings || []);
        setActivePaper(null);
      }
    } catch (e) {
      msgApi.error(String(e));
    }
  };

  const handleBuildMap = async () => {
    if (!run) return;
    setBuilding(true);
    setProgressPct(5);
    setWarnings([]);

    try {
      const res = await fetch(`/api/research/${run.run_id}/build-map`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          queries: draftQueries,
          year_from: yearFrom,
          year_to: yearTo,
          mode,
          llm: llmCfg,
        }),
      });
      if (!res.body) throw new Error("Empty SSE stream");
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split("\n\n");
        buffer = frames.pop() || "";

        for (const frame of frames) {
          const evMatch = frame.match(/^event:\s*(.+)$/m);
          const dataMatch = frame.match(/^data:\s*(.+)$/m);
          if (!evMatch || !dataMatch) continue;
          const ev = evMatch[1].trim();
          const data = JSON.parse(dataMatch[1]);
          if (ev === "stage") {
            if (data.stage === "collecting") setProgressPct(18);
            if (data.stage === "snowballing") setProgressPct(56);
            if (data.stage === "mapping") setProgressPct(84);
          } else if (ev === "progress") {
            const ratio = data.total ? data.current / data.total : 0;
            if (data.stage === "collecting") setProgressPct(Math.round(18 + ratio * 34));
            if (data.stage === "snowballing") setProgressPct(Math.round(56 + ratio * 25));
          } else if (ev === "warning") {
            setWarnings((prev) => [...prev, data.message]);
          } else if (ev === "map_ready" && data.run) {
            setRun(data.run);
            setProgressPct(100);
            const allIds = (data.run.landscape_map?.branches || []).flatMap((b: { papers: MapPaperNode[] }) =>
              b.papers.map((p) => p.id)
            );
            setSelectedIds(allIds);
            loadHistory();
          } else if (ev === "error") {
            msgApi.error(data.message || "生成失败");
          }
        }
      }
    } catch (e) {
      msgApi.error(`生成地图失败: ${String(e)}`);
    } finally {
      setBuilding(false);
    }
  };

  const persistSelection = (nextIds: string[]) => {
    setSelectedIds(nextIds);
    if (!run) return;
    fetch(`/api/research/${run.run_id}/select`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ selected_paper_ids: nextIds }),
    }).catch(() => {});
  };

  const togglePaper = (paper: MapPaperNode) => {
    const exists = selectedIds.includes(paper.id);
    const next = exists ? selectedIds.filter((x) => x !== paper.id) : [...selectedIds, paper.id];
    persistSelection(next);
  };

  const toggleBranch = (branchId: string) => {
    const br = run?.landscape_map?.branches.find((b) => b.id === branchId);
    if (!br || !br.papers.length) return;
    const brIds = br.papers.map((p) => p.id);
    const allSel = brIds.every((id) => selectedIds.includes(id));
    const next = allSel
      ? selectedIds.filter((id) => !brIds.includes(id))
      : Array.from(new Set([...selectedIds, ...brIds]));
    persistSelection(next);
  };

  const handleDeliver = async (action: "citations" | "review" | "pptx", format = "gbt7714") => {
    if (!run) return;
    setDeliverBusy(action === "citations" ? format : action);
    try {
      const res = await fetch(`/api/research/${run.run_id}/deliver`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action,
          format,
          selected_paper_ids: selectedIds,
          institution,
          llm: llmCfg,
          filename: pptFilename,
        }),
      });
      const data = await res.json();
      if (data.error) {
        msgApi.error(data.error);
        return;
      }
      if (action === "citations") {
        setCitationLabel(format === "bibtex" ? "BibTeX" : "GB/T 7714-2015");
        setCitationText(data.formatted_text || "");
        setCitationModalOpen(true);
      } else if (action === "review") {
        setReviewMarkdown(data.markdown || "");
        setReviewModalOpen(true);
      } else if (action === "pptx" && data.download_url) {
        const fname = data.download_url.split("/").pop() || pptFilename;
        setLastPptx({ download_url: data.download_url, slide_count: data.slide_count, filename: fname });
        msgApi.success(`已生成 ${data.slide_count} 页组会 PPTX`);
      }
    } catch (e) {
      msgApi.error(String(e));
    } finally {
      setDeliverBusy(null);
    }
  };

  const totalPapersOnMap = run?.landscape_map
    ? run.landscape_map.branches.reduce((acc, b) => acc + b.papers.length, 0)
    : 0;

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", background: "#F8FAFC", minHeight: 0 }}>
      {contextHolder}
      {/* Top Bar */}
      <div
        style={{
          height: 52,
          background: "#FFFFFF",
          borderBottom: "1px solid #E2E8F0",
          padding: "0 20px",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          flexShrink: 0,
        }}
      >
        <Space size={12}>
          <CompassOutlined style={{ color: institution.primary_color, fontSize: 18 }} />
          <Text strong style={{ fontSize: 15 }}>方向文献调研</Text>
        </Space>
        <Space>
          {runsHistory.length > 0 && (
            <Select
              size="small"
              placeholder="历史调研记录"
              suffixIcon={<HistoryOutlined />}
              style={{ width: 200 }}
              value={run?.run_id}
              onChange={handleOpenRun}
              options={runsHistory.map((r) => ({
                value: r.run_id,
                label: `${r.topic} (${r.mode === "deep" ? "深度" : "快速"})`,
              }))}
            />
          )}
          {run && (
            <Button size="small" icon={<ReloadOutlined />} onClick={() => { setRun(null); setActivePaper(null); setSelectedIds([]); }}>
              新调研
            </Button>
          )}
        </Space>
      </div>

      {/* Main Content */}
      <div style={{ flex: 1, overflowY: "auto", padding: 18 }}>
        {/* STEP 1: Input Direction */}
        {!run && (
          <div style={{ maxWidth: 680, margin: "84px auto" }}>
            <Card>
              <Space direction="vertical" style={{ width: "100%" }} size={16}>
                <Title level={4} style={{ margin: 0, fontWeight: 500, lineHeight: 1.5 }}>
                  {greeting}
                </Title>

                <Input
                  size="large"
                  value={topicInput}
                  onChange={(e) => setTopicInput(e.target.value)}
                  onPressEnter={handlePlan}
                  placeholder="输入研究方向..."
                />

                <div style={{ display: "flex", flexWrap: "wrap", gap: 16, alignItems: "center", justifyContent: "space-between" }}>
                  <Segmented
                    value={mode}
                    onChange={(v) => setMode(v as ResearchMode)}
                    options={[
                      { label: "快速（30–50 篇）", value: "fast" },
                      { label: "深度（50–100 篇）", value: "deep" },
                    ]}
                  />
                  <Space>
                    <InputNumber min={2000} max={2027} value={yearFrom} onChange={(v) => setYearFrom(Number(v) || 2024)} style={{ width: 84 }} />
                    <Text type="secondary">–</Text>
                    <InputNumber min={2000} max={2027} value={yearTo} onChange={(v) => setYearTo(Number(v) || 2026)} style={{ width: 84 }} />
                  </Space>
                </div>

                <Button
                  type="primary"
                  size="large"
                  block
                  loading={planning}
                  onClick={handlePlan}
                >
                  开始调研
                </Button>
              </Space>
            </Card>
          </div>
        )}

        {/* STEP 2: Review/Edit Sub-queries */}
        {run && !run.landscape_map && (
          <div style={{ maxWidth: 920, margin: "12px auto" }}>
            <Card
              title={
                <Space>
                  <Text strong>确认检索方向</Text>
                  <Tag color="blue">{run.topic}</Tag>
                  <Tag>{run.year_from}–{run.year_to}</Tag>
                </Space>
              }
              extra={
                <Button
                  size="small"
                  icon={<PlusOutlined />}
                  onClick={() =>
                    setDraftQueries((prev) => [
                      ...prev,
                      { id: `q_${Date.now()}`, name: "新增子方向", query: `${run.topic} `, enabled: true },
                    ])
                  }
                >
                  添加子方向
                </Button>
              }
            >
              <Space direction="vertical" style={{ width: "100%" }} size={10}>
                {draftQueries.map((q) => (
                  <div
                    key={q.id}
                    style={{
                      display: "grid",
                      gridTemplateColumns: "48px 200px 1fr 36px",
                      gap: 10,
                      alignItems: "center",
                    }}
                  >
                    <Switch
                      size="small"
                      checked={q.enabled}
                      onChange={(chk) =>
                        setDraftQueries((prev) => prev.map((x) => (x.id === q.id ? { ...x, enabled: chk } : x)))
                      }
                    />
                    <Input
                      value={q.name}
                      placeholder="中文子方向"
                      onChange={(e) =>
                        setDraftQueries((prev) => prev.map((x) => (x.id === q.id ? { ...x, name: e.target.value } : x)))
                      }
                    />
                    <Input
                      value={q.query}
                      placeholder="English search keywords"
                      onChange={(e) =>
                        setDraftQueries((prev) => prev.map((x) => (x.id === q.id ? { ...x, query: e.target.value } : x)))
                      }
                    />
                    <Button
                      type="text"
                      danger
                      icon={<DeleteOutlined />}
                      onClick={() => setDraftQueries((prev) => prev.filter((x) => x.id !== q.id))}
                    />
                  </div>
                ))}

                {building && (
                  <div style={{ marginTop: 12 }}>
                    <Progress percent={progressPct} strokeColor={institution.primary_color} />
                  </div>
                )}

                {warnings.length > 0 && (
                  <Alert
                    type="warning"
                    showIcon
                    message={`部分数据源触发降级或限流（${warnings.length} 条提示），已自动跳过并继续。`}
                  />
                )}

                <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 12, gap: 10 }}>
                  <Button
                    type="primary"
                    size="large"
                    icon={<PlayCircleOutlined />}
                    loading={building}
                    onClick={handleBuildMap}
                  >
                    开始检索并生成文献地图
                  </Button>
                </div>
              </Space>
            </Card>
          </div>
        )}

        {/* STEP 3: Interactive Direction Literature Map */}
        {run && run.landscape_map && (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
              <Space wrap>
                <Text strong style={{ fontSize: 16 }}>方向文献地图 · {run.landscape_map.topic}</Text>
                <Tag color="blue">{run.landscape_map.year_from}–{run.landscape_map.year_to}</Tag>
                <Tag>{totalPapersOnMap} 篇</Tag>
                {warnings.length > 0 && <Tag color="warning">提示 {warnings.length}</Tag>}
              </Space>
              <Space>
                <Button size="small" onClick={() => setRun({ ...run, landscape_map: null })}>
                  返回调整检索式
                </Button>
                <Button size="small" icon={<FileImageOutlined />} onClick={() => exportSvgAsPng(svgRef.current, `${run.topic}_文献地图.png`)}>
                  导出 PNG
                </Button>
                <Button size="small" icon={<DownloadOutlined />} onClick={() => exportSvgElement(svgRef.current, `${run.topic}_文献地图.svg`)}>
                  导出 SVG
                </Button>
              </Space>
            </div>

            <div style={{ display: "grid", gridTemplateColumns: "1fr 310px", gap: 14, alignItems: "start" }}>
              <LandscapeMap
                data={run.landscape_map}
                primaryColor={institution.primary_color}
                selectedIds={selectedIds}
                activePaperId={activePaper?.id}
                onTogglePaper={togglePaper}
                onToggleBranch={toggleBranch}
                onInspectPaper={setActivePaper}
                svgRefExternal={svgRef}
              />

              {/* Right Paper Detail & Selection Basket */}
              <Card
                size="small"
                title={activePaper ? "论文详情" : "选择与操作"}
                style={{ position: "sticky", top: 0 }}
              >
                {activePaper ? (
                  <Space direction="vertical" style={{ width: "100%" }} size={8}>
                    <Text strong style={{ fontSize: 13.5, lineHeight: 1.45 }}>{activePaper.title}</Text>
                    <Space size={4} wrap>
                      {activePaper.cas_tier && <Tag color={activePaper.cas_tier.includes("1区") ? "green" : "blue"}>{activePaper.cas_tier}</Tag>}
                      {activePaper.year && <Tag>{activePaper.year}</Tag>}
                      {activePaper.is_open_access && <Tag color="green">OA</Tag>}
                      <Tag color="purple">质量分 {activePaper.quality_score}</Tag>
                    </Space>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      期刊：{activePaper.venue || "-"}
                    </Text>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      作者：{activePaper.authors.slice(0, 4).join(", ") || "-"}
                    </Text>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      被引：{activePaper.citation_count ?? 0}
                    </Text>
                    {activePaper.doi && (
                      <Text copyable style={{ fontSize: 12 }}>DOI: {activePaper.doi}</Text>
                    )}
                    {!activePaper.doi && activePaper.arxiv_id && (
                      <Text copyable style={{ fontSize: 12 }}>arXiv: {activePaper.arxiv_id}</Text>
                    )}
                  </Space>
                ) : (
                  <Empty
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                    description="点击左侧任意论文查看详情或切换勾选"
                  />
                )}
              </Card>
            </div>

            {/* Bottom Export Action Bar */}
            <Card size="small">
              <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
                <Space>
                  <Text>已选 <Text strong style={{ color: institution.primary_color }}>{selectedIds.length}</Text> 篇论文</Text>
                  <Button
                    size="small"
                    type="link"
                    onClick={() => {
                      const allIds = run.landscape_map!.branches.flatMap((b) => b.papers.map((p) => p.id));
                      persistSelection(selectedIds.length === allIds.length ? [] : allIds);
                    }}
                  >
                    {selectedIds.length === totalPapersOnMap ? "取消全选" : "全选"}
                  </Button>
                </Space>
                <Space wrap>
                  <Button
                    icon={<FileImageOutlined />}
                    onClick={() => exportSvgAsPng(svgRef.current, `${run.topic}_文献地图.png`)}
                  >
                    导出地图 PNG
                  </Button>
                  <Button
                    loading={deliverBusy === "gbt7714"}
                    onClick={() => handleDeliver("citations", "gbt7714")}
                  >
                    国标引文
                  </Button>
                  <Button
                    loading={deliverBusy === "bibtex"}
                    onClick={() => handleDeliver("citations", "bibtex")}
                  >
                    BibTeX
                  </Button>
                  <Button
                    icon={<FileTextOutlined />}
                    loading={deliverBusy === "review"}
                    onClick={() => handleDeliver("review")}
                  >
                    综述与 Gap 报告
                  </Button>
                  <Button
                    type="primary"
                    icon={<FilePptOutlined />}
                    disabled={selectedIds.length === 0}
                    onClick={() => {
                      setLastPptx(null);
                      setPptModalOpen(true);
                    }}
                  >
                    生成组会 PPTX
                  </Button>
                </Space>
              </div>
            </Card>
          </div>
        )}
      </div>

      {/* Review Markdown Modal */}
      <Modal
        title="文献综述与 Research Gap 报告"
        open={reviewModalOpen}
        onCancel={() => setReviewModalOpen(false)}
        width={780}
        footer={[
          <Button
            key="copy"
            type="primary"
            icon={<CopyOutlined />}
            onClick={() => {
              navigator.clipboard.writeText(reviewMarkdown);
              msgApi.success("已复制 Markdown 报告");
            }}
          >
            复制 Markdown
          </Button>,
          <Button key="close" onClick={() => setReviewModalOpen(false)}>关闭</Button>,
        ]}
      >
        <div className="md-body" style={{ maxHeight: 520, overflowY: "auto", fontSize: 13.5, lineHeight: 1.65 }}>
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{reviewMarkdown}</ReactMarkdown>
        </div>
      </Modal>

      {/* Citations Modal */}
      <Modal
        title={`导出引文 (${citationLabel})`}
        open={citationModalOpen}
        onCancel={() => setCitationModalOpen(false)}
        width={720}
        footer={[
          <Button
            key="copy"
            type="primary"
            icon={<CopyOutlined />}
            onClick={() => {
              navigator.clipboard.writeText(citationText);
              msgApi.success("已复制到剪贴板");
            }}
          >
            一键复制
          </Button>,
          <Button key="close" onClick={() => setCitationModalOpen(false)}>关闭</Button>,
        ]}
      >
        <Input.TextArea value={citationText} readOnly autoSize={{ minRows: 8, maxRows: 18 }} />
      </Modal>

      {/* Optional PPTX Export Modal */}
      <Modal
        title="用所选内容生成组会 PPTX"
        open={pptModalOpen}
        onCancel={() => setPptModalOpen(false)}
        footer={null}
        width={480}
      >
        <Space direction="vertical" style={{ width: "100%" }} size={12}>
          <div>
            <Text type="secondary" style={{ fontSize: 12 }}>输出文件名</Text>
            <Input value={pptFilename} onChange={(e) => setPptFilename(e.target.value)} />
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              母版：{institution.university} · 已选 {selectedIds.length} 篇
            </Text>
            <Button size="small" type="link" onClick={() => { setPptModalOpen(false); onOpenSettings("institution"); }}>
              修改高校母版
            </Button>
          </div>
          <Button
            type="primary"
            block
            icon={<FilePptOutlined />}
            loading={deliverBusy === "pptx"}
            onClick={() => handleDeliver("pptx")}
          >
            立即编译单个 PPTX
          </Button>
          {lastPptx && (
            <Alert
              type="success"
              showIcon
              icon={<CheckCircleOutlined />}
              message={`已生成 ${lastPptx.filename}（${lastPptx.slide_count} 页）`}
              action={
                <Space size={6}>
                  <Button
                    size="small"
                    onClick={async () => {
                      const r = await fetch("/api/save-pptx", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ filename: lastPptx.filename }),
                      });
                      const d = await r.json();
                      if (d.ok && d.saved_path) {
                        msgApi.success(`已保存至：${d.saved_path}`);
                      } else if (d.fallback_download) {
                        const a = document.createElement("a");
                        a.href = lastPptx.download_url;
                        a.download = lastPptx.filename;
                        a.click();
                      } else if (!d.cancelled && d.error) {
                        msgApi.error(d.error);
                      }
                    }}
                  >
                    另存为...
                  </Button>
                  <a href={lastPptx.download_url} download>
                    <Button type="primary" size="small" icon={<DownloadOutlined />}>下载</Button>
                  </a>
                </Space>
              }
            />
          )}
        </Space>
      </Modal>
    </div>
  );
}
