import { useEffect, useMemo, useRef, useState } from "react";
import {
  BankOutlined,
  BookOutlined,
  CheckCircleOutlined,
  ClearOutlined,
  CloudDownloadOutlined,
  CompassOutlined,
  CopyOutlined,
  DeleteOutlined,
  DownloadOutlined,
  ExperimentOutlined,
  FilePptOutlined,
  FileTextOutlined,
  MessageOutlined,
  PlusOutlined,
  RobotOutlined,
  SearchOutlined,
  SendOutlined,
  SettingOutlined,
  UploadOutlined,
  UserOutlined,
} from "@ant-design/icons";
import {
  Alert,
  Avatar,
  Badge,
  Button,
  Card,
  Checkbox,
  ColorPicker,
  ConfigProvider,
  Drawer,
  Empty,
  Input,
  Layout,
  message,
  Modal,
  Select,
  Space,
  Spin,
  Switch,
  Table,
  Tag,
  Tooltip,
  Typography,
  Upload,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import ResearchPanel from "./components/ResearchPanel";
import type {
  ChatMessage,
  InstitutionConfig,
  LLMConfig,
  Paper,
  ProviderKind,
  ResearchSession,
  ToolTrace,
  UniversityPreset,
} from "./types";

const { Sider, Content } = Layout;
const { Title, Text, Paragraph } = Typography;

const LLM_PRESETS: Record<string, { label: string; provider: ProviderKind; base_url: string; model: string }> = {
  deepseek: { label: "DeepSeek (OpenAI 兼容)", provider: "openai_compatible", base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
  openai: { label: "OpenAI (GPT-4o / o3)", provider: "openai_compatible", base_url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
  anthropic: { label: "Anthropic Claude", provider: "anthropic", base_url: "https://api.anthropic.com/v1", model: "claude-3-7-sonnet-20250219" },
  gemini: { label: "Google Gemini", provider: "gemini", base_url: "https://generativelanguage.googleapis.com/v1beta", model: "gemini-2.5-flash" },
  qwen: { label: "通义千问 DashScope", provider: "openai_compatible", base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", model: "qwen-plus" },
  ollama: { label: "本地 Ollama (免 Key)", provider: "openai_compatible", base_url: "http://127.0.0.1:11434/v1", model: "qwen2.5:14b" },
  custom: { label: "自定义 OpenAI 兼容接口", provider: "openai_compatible", base_url: "", model: "" },
};

function pickGreeting(): string {
  const hr = new Date().getHours();
  if (hr >= 22 || hr < 5) return "这么晚还在查文献，输入方向即可开始。";
  if (hr < 12) return "早安，今天离毕业又近了 0.01%。";
  if (hr < 18) return "下午好，如果实验暂时没出结果，可以先看看文献。";
  return "晚上好，白天的实验辛苦了，查文献的体力活现在归我。";
}

const DEFAULT_INSTITUTION: InstitutionConfig = {
  university: "XX 大学",
  university_en: "Academic Presentation",
  primary_color: "#0F4C81",
  motto: "博学笃志 · 求实创新",
  presenter: "",
  advisor: "",
  contact: "",
  logo_path: null,
};

function createNewSession(title = "新建科研课题"): ResearchSession {
  return {
    id: `sess_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
    title,
    updatedAt: Date.now(),
    messages: [],
    papers: [],
  };
}

function paperId(p: Paper, idx = 0): string {
  return p.doi || p.arxiv_id || p.openalex_id || `${p.title}_${idx}`;
}

export default function App() {
  const [msgApi, contextHolder] = message.useMessage();
  const greeting = useMemo(() => pickGreeting(), []);
  const [navMode, setNavMode] = useState<"research" | "studio" | "search">("research");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsTab, setSettingsTab] = useState<"llm" | "institution" | "cas" | "about">("llm");
  const [journalTagsCount, setJournalTagsCount] = useState<number>(0);

  // BYOK LLM State
  const [presetKey, setPresetKey] = useState<string>(() => {
    try {
      return JSON.parse(localStorage.getItem("os_llm_cfg") || "{}").presetKey || "deepseek";
    } catch {
      return "deepseek";
    }
  });
  const [llmCfg, setLlmCfg] = useState<LLMConfig>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem("os_llm_cfg") || "{}");
      if (saved.llmCfg) return saved.llmCfg;
    } catch {
      // ignore
    }
    return {
      provider: "openai_compatible",
      base_url: "https://api.deepseek.com/v1",
      model: "deepseek-chat",
      api_key: "",
    };
  });
  const [testingLlm, setTestingLlm] = useState(false);

  // Institution State
  const [presets, setPresets] = useState<UniversityPreset[]>([]);
  const [institution, setInstitution] = useState<InstitutionConfig>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem("os_inst_cfg") || "null");
      if (saved) return saved;
    } catch {
      // ignore
    }
    return DEFAULT_INSTITUTION;
  });
  const [logoPreviewUrl, setLogoPreviewUrl] = useState<string | null>(null);
  const [pptReady, setPptReady] = useState<boolean>(true);

  // Sessions & Evidence Basket
  const [sessions, setSessions] = useState<ResearchSession[]>(() => {
    try {
      const raw = JSON.parse(localStorage.getItem("os_sessions_v1") || "null");
      if (Array.isArray(raw) && raw.length > 0) return raw;
    } catch {
      // ignore
    }
    return [createNewSession("默认科研课题")];
  });
  const [activeSessionId, setActiveSessionId] = useState<string>(() => sessions[0]?.id || "");
  const [checkedPaperIds, setCheckedPaperIds] = useState<string[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [chatBusy, setChatBusy] = useState(false);

  // Direct Search State
  const [searchQuery, setSearchQuery] = useState("");
  const [mdpiOnly, setMdpiOnly] = useState(false);
  const [oaOnly, setOaOnly] = useState(false);
  const [searchBusy, setSearchBusy] = useState(false);
  const [searchResults, setSearchResults] = useState<Paper[]>([]);
  const [selectedSearchKeys, setSelectedSearchKeys] = useState<React.Key[]>([]);

  // Deliverables Modals (Citations & Optional PPTX)
  const [citationModalOpen, setCitationModalOpen] = useState(false);
  const [citationText, setCitationText] = useState("");
  const [citationFormat, setCitationFormat] = useState("GB/T 7714-2015");
  const [pptModalOpen, setPptModalOpen] = useState(false);
  const [pptTopic, setPptTopic] = useState("前沿文献调研汇报");
  const [pptSubtitle, setPptSubtitle] = useState("多源文献检索核验与横向对比");
  const [pptFilename, setPptFilename] = useState("research_report.pptx");
  const [pptBusy, setPptBusy] = useState(false);
  const [lastPptxResult, setLastPptxResult] = useState<{ download_url: string; slide_count: number; filename: string } | null>(null);
  const [updateInfo, setUpdateInfo] = useState<{
    current_version: string;
    latest_tag?: string | null;
    latest_version?: string | null;
    has_update: boolean;
    release_url?: string;
    download_url?: string | null;
    asset_name?: string | null;
    asset_size?: number | null;
  } | null>(null);
  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [downloadingUpdate, setDownloadingUpdate] = useState(false);
  const [downloadedInstaller, setDownloadedInstaller] = useState<{
    saved_path: string;
    filename: string;
    size_bytes: number;
  } | null>(null);
  const [restartPromptOpen, setRestartPromptOpen] = useState(false);

  const settingsLoadedRef = useRef(false);
  const activeSession = sessions.find((s) => s.id === activeSessionId) || sessions[0];

  useEffect(() => {
    localStorage.setItem("os_llm_cfg", JSON.stringify({ presetKey, llmCfg }));
    if (settingsLoadedRef.current) {
      fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ presetKey, llmCfg }),
      }).catch(() => {});
    }
  }, [presetKey, llmCfg]);

  useEffect(() => {
    localStorage.setItem("os_inst_cfg", JSON.stringify(institution));
    if (settingsLoadedRef.current) {
      fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ institution }),
      }).catch(() => {});
    }
  }, [institution]);

  useEffect(() => {
    localStorage.setItem("os_sessions_v1", JSON.stringify(sessions.slice(0, 20)));
  }, [sessions]);

  const runUpdateCheck = async (silent = false) => {
    if (!silent) setCheckingUpdate(true);
    try {
      const res = await fetch("/api/check-update");
      const data = await res.json();
      setUpdateInfo(data);
      if (data.pending_update?.saved_path) {
        setDownloadedInstaller(data.pending_update);
      }
      if (data.has_update) {
        if (data.pending_update?.saved_path && silent) {
          msgApi.info(`新版本 ${data.latest_tag} 安装包已就绪，重启软件或前往「系统设置」即可自动完成更新`);
        } else if (data.download_url && silent) {
          msgApi.info(`发现新版本 ${data.latest_tag}，可在系统设置「版本与更新」中一键下载安装`);
        } else if (!silent) {
          msgApi.info(`发现新版本 ${data.latest_tag}`);
        }
      } else if (!silent) {
        msgApi.success(`当前已是最新版本 (v${data.current_version})`);
      }
    } catch {
      if (!silent) msgApi.warning("检查更新失败，请检查网络连接");
    } finally {
      if (!silent) setCheckingUpdate(false);
    }
  };

  const handleLaunchInstaller = async (overridePath?: string) => {
    const targetPath = overridePath || downloadedInstaller?.saved_path;
    if (!targetPath) return;
    try {
      const res = await fetch("/api/launch-installer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ saved_path: targetPath }),
      });
      const data = await res.json();
      if (res.ok) {
        msgApi.success("正在关闭当前程序并静默安装新版本，安装完成后将自动重启...");
      } else {
        msgApi.error(data.error || "启动失败");
      }
    } catch (e) {
      msgApi.error(String(e));
    }
  };

  const handleDownloadUpdate = async () => {
    setDownloadingUpdate(true);
    try {
      const res = await fetch("/api/download-update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          download_url: updateInfo?.download_url,
          asset_name: updateInfo?.asset_name,
          asset_size: updateInfo?.asset_size,
          latest_version: updateInfo?.latest_version || updateInfo?.latest_tag,
        }),
      });
      const data = await res.json();
      if (res.ok && data.saved_path) {
        setDownloadedInstaller(data);
        setRestartPromptOpen(true);
        msgApi.success(`已下载安装包：${data.filename}`);
      } else {
        msgApi.error(data.error || "下载更新失败");
      }
    } catch (e) {
      msgApi.error(`下载异常: ${String(e)}`);
    } finally {
      setDownloadingUpdate(false);
    }
  };

  useEffect(() => {
    fetch("/api/settings")
      .then((r) => r.json())
      .then((saved) => {
        if (saved && typeof saved === "object") {
          if (saved.presetKey) setPresetKey(saved.presetKey);
          if (saved.llmCfg) setLlmCfg((prev) => ({ ...prev, ...saved.llmCfg }));
          if (saved.institution) setInstitution((prev) => ({ ...prev, ...saved.institution }));
        }
      })
      .catch(() => {})
      .finally(() => {
        settingsLoadedRef.current = true;
      });
    fetch("/api/health")
      .then((r) => r.json())
      .then((data) => {
        setPptReady(Boolean(data.ppt_master_ready));
        if (typeof data.journal_tags_count === "number") setJournalTagsCount(data.journal_tags_count);
        if (Array.isArray(data.presets)) setPresets(data.presets);
      })
      .catch(() => {
        msgApi.warning("后端服务连接失败，请确认 openscholar-studio 正在运行");
      });
    fetch("/api/pending-update")
      .then((r) => r.json())
      .then((data) => {
        if (data?.pending?.saved_path) {
          setDownloadedInstaller(data.pending);
        }
      })
      .catch(() => {});
    runUpdateCheck(true);
  }, [msgApi]);

  const updateActiveSession = (updater: (sess: ResearchSession) => ResearchSession) => {
    setSessions((prev) =>
      prev.map((s) => (s.id === activeSession.id ? updater({ ...s, updatedAt: Date.now() }) : s))
    );
  };

  const mergePapersIntoSession = (newPapers: Paper[]) => {
    if (!newPapers.length) return;
    updateActiveSession((sess) => {
      const existingIds = new Set(sess.papers.map((p, idx) => paperId(p, idx)));
      const additions = newPapers.filter((p, idx) => !existingIds.has(paperId(p, idx)));
      return { ...sess, papers: [...sess.papers, ...additions] };
    });
    const addedIds = newPapers.map((p, idx) => paperId(p, idx));
    setCheckedPaperIds((prev) => Array.from(new Set([...prev, ...addedIds])));
  };

  const handleNewSession = () => {
    const s = createNewSession(`课题 ${sessions.length + 1}`);
    setSessions((prev) => [s, ...prev]);
    setActiveSessionId(s.id);
    setCheckedPaperIds([]);
    setNavMode("studio");
  };

  const handleDeleteSession = (id: string) => {
    if (sessions.length <= 1) {
      updateActiveSession((s) => ({ ...s, messages: [], papers: [], title: "默认科研课题" }));
      setCheckedPaperIds([]);
      return;
    }
    const next = sessions.filter((s) => s.id !== id);
    setSessions(next);
    if (activeSessionId === id) {
      setActiveSessionId(next[0].id);
      setCheckedPaperIds([]);
    }
  };

  const handlePresetChange = (key: string) => {
    setPresetKey(key);
    const p = LLM_PRESETS[key];
    if (p && key !== "custom") {
      setLlmCfg((prev) => ({
        ...prev,
        provider: p.provider,
        base_url: p.base_url,
        model: p.model,
      }));
    }
  };

  const handleUniversityPreset = (id: string) => {
    const found = presets.find((p) => p.id === id);
    if (!found) return;
    setInstitution((prev) => ({
      ...prev,
      university: found.id === "generic" ? "" : found.university,
      university_en: found.university_en,
      primary_color: found.primary_color,
      motto: found.motto,
      logo_path: found.logo_path || "",
    }));
    if (!found.logo_path) {
      setLogoPreviewUrl(null);
    }
    msgApi.success(found.id === "generic" ? "已切换为通用高校模板，请填写学校名称与校训" : `已切换默认高校为：${found.university}`);
  };

  const handleTestLlm = async () => {
    setTestingLlm(true);
    try {
      const res = await fetch("/api/test-llm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ llm: llmCfg }),
      });
      const data = await res.json();
      if (data.ok) msgApi.success(data.message || "模型连接成功");
      else msgApi.error(data.message || "连接失败");
    } catch (e) {
      msgApi.error(String(e));
    } finally {
      setTestingLlm(false);
    }
  };

  const sendChatMessage = async (overrideText?: string) => {
    const text = (overrideText ?? chatInput).trim();
    if (!text || chatBusy) return;
    if (!overrideText) setChatInput("");
    setNavMode("studio");

    const userMsg: ChatMessage = { id: `u_${Date.now()}`, role: "user", content: text };
    const assistantId = `a_${Date.now()}`;
    const assistantPlaceholder: ChatMessage = { id: assistantId, role: "assistant", content: "", tools: [] };
    const historyPayload = [...activeSession.messages, userMsg].map((m) => ({ role: m.role, content: m.content }));

    updateActiveSession((sess) => ({
      ...sess,
      title: sess.messages.length === 0 ? text.slice(0, 18) : sess.title,
      messages: [...sess.messages, userMsg, assistantPlaceholder],
    }));
    setChatBusy(true);

    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          llm: llmCfg,
          messages: historyPayload,
          institution,
        }),
      });
      if (!res.body) throw new Error("Empty response stream");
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

          if (ev === "tool_call") {
            const trace: ToolTrace = { id: data.id, name: data.name, arguments: data.arguments || {}, done: false };
            updateActiveSession((sess) => ({
              ...sess,
              messages: sess.messages.map((m) => (m.id === assistantId ? { ...m, tools: [...(m.tools || []), trace] } : m)),
            }));
          } else if (ev === "tool_result") {
            const count = data.result?.papers?.length ?? data.result?.slide_count ?? "";
            const summary = count !== "" ? `完成 (${count})` : "完成";
            updateActiveSession((sess) => ({
              ...sess,
              messages: sess.messages.map((m) =>
                m.id === assistantId
                  ? { ...m, tools: (m.tools || []).map((t) => (t.id === data.id ? { ...t, done: true, summary } : t)) }
                  : m
              ),
            }));
          } else if (ev === "papers_found") {
            mergePapersIntoSession(data.papers || []);
          } else if (ev === "pptx_ready") {
            updateActiveSession((sess) => ({
              ...sess,
              messages: sess.messages.map((m) => (m.id === assistantId ? { ...m, pptxPath: data.pptx_path } : m)),
            }));
          } else if (ev === "assistant") {
            updateActiveSession((sess) => ({
              ...sess,
              messages: sess.messages.map((m) => (m.id === assistantId ? { ...m, content: data.content || "" } : m)),
            }));
          } else if (ev === "error") {
            updateActiveSession((sess) => ({
              ...sess,
              messages: sess.messages.map((m) =>
                m.id === assistantId ? { ...m, content: `**提示**：${data.message}` } : m
              ),
            }));
          }
        }
      }
    } catch (e) {
      updateActiveSession((sess) => ({
        ...sess,
        messages: sess.messages.map((m) =>
          m.id === assistantId ? { ...m, content: `**请求异常**：${String(e)}` } : m
        ),
      }));
    } finally {
      setChatBusy(false);
    }
  };

  const runSearch = async () => {
    const q = searchQuery.trim();
    if (!q) return;
    setSearchBusy(true);
    try {
      const res = await fetch("/api/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: q, limit: 15, mdpi_only: mdpiOnly, open_access_only: oaOnly }),
      });
      const data = await res.json();
      setSearchResults(data.papers || []);
      setSelectedSearchKeys([]);
    } catch (e) {
      msgApi.error(`检索失败: ${String(e)}`);
    } finally {
      setSearchBusy(false);
    }
  };

  const sessionSelectedPapers = activeSession.papers.filter((p, idx) =>
    checkedPaperIds.includes(paperId(p, idx))
  );
  const effectivePapers = sessionSelectedPapers.length ? sessionSelectedPapers : activeSession.papers;

  const handleExportCitations = async (papersList: Paper[], fmt: "gbt7714" | "bibtex" | "ris" | "apa", label: string) => {
    const ids = papersList.map((p) => p.doi || p.arxiv_id).filter(Boolean) as string[];
    if (!ids.length) {
      msgApi.warning("所选文献暂无可用的 DOI 或 arXiv ID");
      return;
    }
    try {
      const res = await fetch("/api/export-citations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ identifiers: ids, format: fmt }),
      });
      const data = await res.json();
      setCitationFormat(label);
      setCitationText(data.formatted_text || JSON.stringify(data, null, 2));
      setCitationModalOpen(true);
    } catch (e) {
      msgApi.error(`导出失败: ${String(e)}`);
    }
  };

  const handleSynthesizeReview = () => {
    if (!effectivePapers.length) {
      msgApi.warning("当前文献池为空，请先通过对话或检索页添加文献");
      return;
    }
    const listText = effectivePapers
      .slice(0, 8)
      .map((p, i) => `[${i + 1}] ${p.title} (${p.venue || "Journal"}, ${p.year || "-"}, ${p.doi || p.arxiv_id || ""})`)
      .join("\n");
    sendChatMessage(
      `请基于以下已核验文献，撰写一份结构化的「研究现状综述、方法对比表（Markdown 三线表）与研究空白（Research Gap）分析」：\n${listText}`
    );
  };

  const compileOptionalPptx = async () => {
    setPptBusy(true);
    try {
      const res = await fetch("/api/generate-pptx", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          topic: pptTopic,
          subtitle: pptSubtitle,
          filename: pptFilename,
          papers: effectivePapers,
          institution,
        }),
      });
      const data = await res.json();
      if (data.download_url) {
        const fname = data.download_url.split("/").pop() || pptFilename;
        setLastPptxResult({ download_url: data.download_url, slide_count: data.slide_count, filename: fname });
        msgApi.success(`已生成 ${data.slide_count} 页组会 PPTX`);
      } else {
        msgApi.error(data.error || "生成失败");
      }
    } catch (e) {
      msgApi.error(`编译失败: ${String(e)}`);
    } finally {
      setPptBusy(false);
    }
  };

  const searchColumns: ColumnsType<Paper> = [
    {
      title: "文献标题与摘要",
      dataIndex: "title",
      key: "title",
      render: (_val, record) => (
        <div>
          <Text strong style={{ fontSize: 14 }}>{record.title}</Text>
          <div style={{ marginTop: 4 }}>
            <Space size={4} wrap>
              {record.venue && <Tag color="blue">{record.venue}</Tag>}
              {record.year && <Tag>{record.year}</Tag>}
              {record.is_open_access && <Tag color="green">OA</Tag>}
              {record.doi && <Tag>{record.doi}</Tag>}
              {!record.doi && record.arxiv_id && <Tag>{`arXiv:${record.arxiv_id}`}</Tag>}
            </Space>
          </div>
          {record.abstract && (
            <Paragraph ellipsis={{ rows: 2 }} type="secondary" style={{ marginTop: 6, marginBottom: 0, fontSize: 12.5 }}>
              {record.abstract}
            </Paragraph>
          )}
        </div>
      ),
    },
    {
      title: "被引",
      dataIndex: "citation_count",
      key: "citation_count",
      width: 80,
      align: "center",
      render: (v) => (v !== null && v !== undefined ? <Tag color="purple">{v}</Tag> : "-"),
    },
  ];

  const selectedFromSearch = searchResults.filter((p, idx) =>
    selectedSearchKeys.includes(paperId(p, idx))
  );

  return (
    <ConfigProvider
      theme={{
        token: {
          colorPrimary: institution.primary_color || "#0F4C81",
          borderRadius: 8,
        },
      }}
    >
      {contextHolder}
      <Layout style={{ height: "100vh", overflow: "hidden", background: "#fff" }}>
        {/* 1. Far-left Icon Rail */}
        <Sider
          width={64}
          theme="light"
          style={{ borderRight: "1px solid #e2e8f0", background: "#f8fafc" }}
        >
          <div style={{ display: "flex", flexDirection: "column", height: "100%", justifyContent: "space-between", padding: "12px 0" }}>
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 12 }}>
              <Tooltip title="OpenScholar Research Studio" placement="right">
                <Avatar size={36} style={{ backgroundColor: institution.primary_color, fontWeight: 700 }}>
                  OS
                </Avatar>
              </Tooltip>
              <Tooltip title="方向调研 Agent（文献地图 + 检查点）" placement="right">
                <Button
                  type={navMode === "research" ? "primary" : "text"}
                  icon={<CompassOutlined style={{ fontSize: 17 }} />}
                  onClick={() => setNavMode("research")}
                  style={{ width: 44, height: 44 }}
                />
              </Tooltip>
              <Tooltip title="科研对话（自由问答 + 文献池）" placement="right">
                <Button
                  type={navMode === "studio" ? "primary" : "text"}
                  icon={<MessageOutlined style={{ fontSize: 17 }} />}
                  onClick={() => setNavMode("studio")}
                  style={{ width: 44, height: 44 }}
                />
              </Tooltip>
              <Tooltip title="跨库文献检索（直连官方源）" placement="right">
                <Button
                  type={navMode === "search" ? "primary" : "text"}
                  icon={<SearchOutlined style={{ fontSize: 17 }} />}
                  onClick={() => setNavMode("search")}
                  style={{ width: 44, height: 44 }}
                />
              </Tooltip>
            </div>

            <div style={{ display: "flex", flexDirection: "column", alignItems: "center" }}>
              <Tooltip title={updateInfo?.has_update ? `发现新版本 ${updateInfo.latest_tag}` : "系统设置"} placement="right">
                <Badge dot={Boolean(updateInfo?.has_update)} offset={[-6, 6]}>
                  <Button
                    type="text"
                    icon={<SettingOutlined style={{ fontSize: 18 }} />}
                    onClick={() => setSettingsOpen(true)}
                    style={{ width: 44, height: 44 }}
                  />
                </Badge>
              </Tooltip>
            </div>
          </div>
        </Sider>

        {/* 1.5 Research Agent Orchestrator Mode */}
        {navMode === "research" && (
          <Layout style={{ minWidth: 0, background: "#f8fafc" }}>
            <ResearchPanel
              llmCfg={llmCfg}
              institution={institution}
              onOpenSettings={(tab) => {
                setSettingsTab(tab);
                setSettingsOpen(true);
              }}
            />
          </Layout>
        )}

        {/* 2. Studio Mode: 3-Column Mature Research Product */}
        {navMode === "studio" && (
          <Layout style={{ minWidth: 0, background: "#fff" }}>
            {/* Column A: Research Topics / Sessions */}
            <Sider
              width={236}
              theme="light"
              style={{ borderRight: "1px solid #e2e8f0", background: "#fcfcfd" }}
            >
              <div style={{ display: "flex", flexDirection: "column", height: "100%", padding: 12 }}>
                <Button
                  type="primary"
                  ghost
                  icon={<PlusOutlined />}
                  block
                  onClick={handleNewSession}
                  style={{ marginBottom: 12 }}
                >
                  新建科研课题
                </Button>
                <Text type="secondary" style={{ fontSize: 11.5, marginBottom: 6, paddingLeft: 4 }}>
                  历史课题
                </Text>
                <div style={{ flex: 1, overflowY: "auto", display: "flex", flexDirection: "column", gap: 4 }}>
                  {sessions.map((s) => {
                    const active = s.id === activeSession.id;
                    return (
                      <div
                        key={s.id}
                        onClick={() => {
                          setActiveSessionId(s.id);
                          setCheckedPaperIds([]);
                        }}
                        style={{
                          padding: "8px 10px",
                          borderRadius: 6,
                          cursor: "pointer",
                          background: active ? "#eff6ff" : "transparent",
                          border: active ? `1px solid ${institution.primary_color}33` : "1px solid transparent",
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "space-between",
                          gap: 6,
                        }}
                      >
                        <div style={{ minWidth: 0, flex: 1 }}>
                          <div
                            style={{
                              fontSize: 13,
                              fontWeight: active ? 600 : 400,
                              whiteSpace: "nowrap",
                              overflow: "hidden",
                              textOverflow: "ellipsis",
                            }}
                          >
                            {s.title}
                          </div>
                          <div style={{ fontSize: 11, color: "#94a3b8" }}>
                            {s.papers.length} 篇文献 · {Math.floor(s.messages.length / 2)} 轮对话
                          </div>
                        </div>
                        <Button
                          type="text"
                          size="small"
                          icon={<DeleteOutlined style={{ fontSize: 12, color: "#94a3b8" }} />}
                          onClick={(e) => {
                            e.stopPropagation();
                            handleDeleteSession(s.id);
                          }}
                        />
                      </div>
                    );
                  })}
                </div>
              </div>
            </Sider>

            {/* Column B: Center Agent Chat & Workflow Canvas */}
            <Content style={{ display: "flex", flexDirection: "column", minWidth: 0, background: "#fff" }}>
              {/* Slim Top Context Bar */}
              <div
                style={{
                  height: 50,
                  borderBottom: "1px solid #e2e8f0",
                  padding: "0 18px",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  flexShrink: 0,
                }}
              >
                <Space size={8}>
                  <ExperimentOutlined style={{ color: institution.primary_color }} />
                  <Text strong style={{ fontSize: 14 }}>{activeSession.title}</Text>
                  <Tag
                    color="processing"
                    style={{ cursor: "pointer", marginLeft: 4 }}
                    onClick={() => {
                      setSettingsTab("llm");
                      setSettingsOpen(true);
                    }}
                  >
                    {llmCfg.model || "点击配置模型 Token"}
                  </Tag>
                </Space>
                <Space>
                  {activeSession.messages.length > 0 && (
                    <Button
                      size="small"
                      icon={<ClearOutlined />}
                      onClick={() => updateActiveSession((s) => ({ ...s, messages: [] }))}
                    >
                      清空对话
                    </Button>
                  )}
                </Space>
              </div>

              {/* Conversation Area */}
              <div style={{ flex: 1, overflowY: "auto", padding: "20px 24px", display: "flex", flexDirection: "column", gap: 16 }}>
                {activeSession.messages.length === 0 ? (
                  <div style={{ margin: "auto", textAlign: "center", maxWidth: 560, padding: "0 16px" }}>
                    <Title level={3} style={{ margin: 0, fontWeight: 500, color: "#1e293b", lineHeight: 1.5 }}>
                      {greeting}
                    </Title>
                  </div>
                ) : (
                  activeSession.messages.map((m) => (
                    <div
                      key={m.id}
                      style={{
                        display: "flex",
                        gap: 10,
                        justifyContent: m.role === "user" ? "flex-end" : "flex-start",
                        maxWidth: 860,
                        width: "100%",
                        margin: "0 auto",
                      }}
                    >
                      {m.role === "assistant" && (
                        <Avatar size={32} icon={<RobotOutlined />} style={{ backgroundColor: institution.primary_color, flexShrink: 0 }} />
                      )}
                      <div style={{ maxWidth: "85%", display: "flex", flexDirection: "column", gap: 8 }}>
                        <div
                          style={{
                            padding: "10px 14px",
                            borderRadius: 8,
                            background: m.role === "user" ? "#f0f5ff" : "#f8fafc",
                            border: m.role === "user" ? "1px solid #d6e4ff" : "1px solid #e2e8f0",
                          }}
                        >
                          {m.role === "assistant" && !m.content && chatBusy ? (
                            <Space><Spin size="small" /><Text type="secondary">思考中...</Text></Space>
                          ) : (
                            <div className="md-body" style={{ fontSize: 14, lineHeight: 1.65 }}>
                              <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown>
                            </div>
                          )}
                        </div>

                        {m.pptxPath && (
                          <Alert
                            type="success"
                            showIcon
                            message={`已生成汇报 PPTX：${m.pptxPath.split(/[\\/]/).pop()}`}
                            action={
                              <a href={`/api/download/${encodeURIComponent(m.pptxPath.split(/[\\/]/).pop() || "")}`} download>
                                <Button type="primary" size="small" icon={<DownloadOutlined />}>
                                  下载
                                </Button>
                              </a>
                            }
                          />
                        )}
                      </div>
                      {m.role === "user" && (
                        <Avatar size={32} icon={<UserOutlined />} style={{ backgroundColor: "#475569", flexShrink: 0 }} />
                      )}
                    </div>
                  ))
                )}
              </div>

              {/* Input Box */}
              <div style={{ padding: "12px 24px 16px", borderTop: "1px solid #e2e8f0", background: "#fff" }}>
                <div style={{ maxWidth: 860, margin: "0 auto", display: "flex", gap: 10, alignItems: "flex-end" }}>
                  <Input.TextArea
                    value={chatInput}
                    onChange={(e) => setChatInput(e.target.value)}
                    onPressEnter={(e) => {
                      if (!e.shiftKey) {
                        e.preventDefault();
                        sendChatMessage();
                      }
                    }}
                    placeholder="输入研究问题..."
                    autoSize={{ minRows: 2, maxRows: 5 }}
                    disabled={chatBusy}
                  />
                  <Button
                    type="primary"
                    icon={<SendOutlined />}
                    loading={chatBusy}
                    onClick={() => sendChatMessage()}
                    style={{ height: 52, width: 90 }}
                  >
                    发送
                  </Button>
                </div>
              </div>
            </Content>

            {/* Column C: Evidence Basket & Optional Deliverables */}
            <Sider
              width={330}
              theme="light"
              style={{ borderLeft: "1px solid #e2e8f0", background: "#fcfcfd" }}
            >
              <div style={{ display: "flex", flexDirection: "column", height: "100%" }}>
                <div
                  style={{
                    height: 50,
                    padding: "0 14px",
                    borderBottom: "1px solid #e2e8f0",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                  }}
                >
                  <Space size={6}>
                    <BookOutlined style={{ color: institution.primary_color }} />
                    <Text strong style={{ fontSize: 13.5 }}>课题文献池</Text>
                    <Badge count={activeSession.papers.length} showZero color={institution.primary_color} />
                  </Space>
                  <Button size="small" type="link" onClick={() => setNavMode("search")}>
                    + 补充检索
                  </Button>
                </div>

                {/* Collected Papers */}
                <div style={{ flex: 1, overflowY: "auto", padding: 12, display: "flex", flexDirection: "column", gap: 8 }}>
                  {activeSession.papers.length === 0 ? (
                    <Empty
                      image={Empty.PRESENTED_IMAGE_SIMPLE}
                      description="暂无文献"
                      style={{ marginTop: 48 }}
                    />
                  ) : (
                    activeSession.papers.map((p, idx) => {
                      const pid = paperId(p, idx);
                      const checked = checkedPaperIds.includes(pid);
                      return (
                        <div
                          key={pid}
                          style={{
                            padding: 10,
                            background: "#fff",
                            border: checked ? `1px solid ${institution.primary_color}` : "1px solid #e2e8f0",
                            borderRadius: 6,
                          }}
                        >
                          <div style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
                            <Checkbox
                              checked={checked}
                              onChange={(e) => {
                                if (e.target.checked) setCheckedPaperIds((prev) => [...prev, pid]);
                                else setCheckedPaperIds((prev) => prev.filter((x) => x !== pid));
                              }}
                            />
                            <div style={{ minWidth: 0, flex: 1 }}>
                              <div style={{ fontSize: 12.5, fontWeight: 600, lineHeight: 1.4 }}>{p.title}</div>
                              <div style={{ marginTop: 4 }}>
                                <Space size={4} wrap>
                                  {p.venue && <Tag style={{ fontSize: 11 }}>{p.venue}</Tag>}
                                  {p.year && <Tag style={{ fontSize: 11 }}>{p.year}</Tag>}
                                  {p.is_open_access && <Tag color="green" style={{ fontSize: 11 }}>OA</Tag>}
                                </Space>
                              </div>
                            </div>
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>

                {/* Optional Deliverables */}
                <div style={{ padding: 12, borderTop: "1px solid #e2e8f0", background: "#fff" }}>
                  <Space direction="vertical" style={{ width: "100%" }} size={8}>
                    <Button
                      block
                      icon={<FileTextOutlined />}
                      disabled={!activeSession.papers.length || chatBusy}
                      onClick={handleSynthesizeReview}
                    >
                      生成文献综述与 Research Gap
                    </Button>
                    <Space style={{ width: "100%" }} size={8}>
                      <Button
                        style={{ flex: 1 }}
                        disabled={!activeSession.papers.length}
                        onClick={() => handleExportCitations(effectivePapers, "gbt7714", "GB/T 7714-2015")}
                      >
                        国标引文
                      </Button>
                      <Button
                        style={{ flex: 1 }}
                        disabled={!activeSession.papers.length}
                        onClick={() => handleExportCitations(effectivePapers, "bibtex", "BibTeX")}
                      >
                        BibTeX
                      </Button>
                    </Space>
                    <Button
                      type="dashed"
                      block
                      icon={<FilePptOutlined />}
                      onClick={() => {
                        setPptTopic(activeSession.title || "前沿文献调研汇报");
                        setLastPptxResult(null);
                        setPptModalOpen(true);
                      }}
                    >
                      导出组会 PPTX（可选项）
                    </Button>
                  </Space>
                </div>
              </div>
            </Sider>
          </Layout>
        )}

        {/* 3. Literature Discovery Mode */}
        {navMode === "search" && (
          <Layout style={{ minWidth: 0, background: "#f8fafc", padding: 16 }}>
            <div style={{ display: "flex", flexDirection: "column", gap: 12, height: "100%" }}>
              <Card size="small">
                <Space wrap style={{ width: "100%", justifyContent: "space-between" }}>
                  <Space wrap>
                    <Input
                      value={searchQuery}
                      onChange={(e) => setSearchQuery(e.target.value)}
                      onPressEnter={runSearch}
                      placeholder="输入学术关键词"
                      style={{ width: 420 }}
                    />
                    <Space>
                      <Switch checked={mdpiOnly} onChange={setMdpiOnly} size="small" />
                      <Text style={{ fontSize: 13 }}>仅 MDPI</Text>
                    </Space>
                    <Space>
                      <Switch checked={oaOnly} onChange={setOaOnly} size="small" />
                      <Text style={{ fontSize: 13 }}>仅 OA</Text>
                    </Space>
                    <Button type="primary" icon={<SearchOutlined />} loading={searchBusy} onClick={runSearch}>
                      检索
                    </Button>
                  </Space>
                  <Space wrap>
                    <Button
                      type="primary"
                      ghost
                      disabled={!selectedFromSearch.length}
                      onClick={() => {
                        mergePapersIntoSession(selectedFromSearch);
                        msgApi.success(`已将 ${selectedFromSearch.length} 篇文献加入「${activeSession.title}」文献池`);
                        setNavMode("studio");
                      }}
                    >
                      加入当前课题文献池 ({selectedFromSearch.length})
                    </Button>
                    <Button
                      disabled={!selectedFromSearch.length}
                      onClick={() => handleExportCitations(selectedFromSearch, "gbt7714", "GB/T 7714-2015")}
                    >
                      导出国标
                    </Button>
                    <Button
                      disabled={!selectedFromSearch.length}
                      onClick={() => handleExportCitations(selectedFromSearch, "bibtex", "BibTeX")}
                    >
                      BibTeX
                    </Button>
                  </Space>
                </Space>
              </Card>

              <div style={{ flex: 1, overflowY: "auto", background: "#fff", borderRadius: 8, border: "1px solid #e2e8f0" }}>
                <Table
                  rowKey={(r, i) => paperId(r, i ?? 0)}
                  columns={searchColumns}
                  dataSource={searchResults}
                  loading={searchBusy}
                  pagination={{ pageSize: 10 }}
                  rowSelection={{ selectedRowKeys: selectedSearchKeys, onChange: setSelectedSearchKeys }}
                  locale={{ emptyText: <Empty description="暂无检索结果" /> }}
                />
              </div>
            </div>
          </Layout>
        )}
      </Layout>

      {/* Unified Settings Drawer (Spacious 2-Column Layout) */}
      <Drawer
        title="系统设置"
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        width={700}
        styles={{
          header: { padding: "16px 24px", borderBottom: "1px solid #e2e8f0" },
          body: { padding: 0, background: "#f8fafc" },
        }}
      >
        <div style={{ display: "flex", height: "100%", minHeight: 0 }}>
          {/* Left Settings Navigation Rail */}
          <div
            style={{
              width: 184,
              flexShrink: 0,
              background: "#ffffff",
              borderRight: "1px solid #e2e8f0",
              padding: "16px 12px",
              display: "flex",
              flexDirection: "column",
              gap: 6,
            }}
          >
            {[
              { key: "llm" as const, label: "模型配置", icon: <RobotOutlined /> },
              { key: "institution" as const, label: "高校母版", icon: <BankOutlined /> },
              { key: "cas" as const, label: "中科院分区", icon: <BookOutlined /> },
              { key: "about" as const, label: "版本与更新", icon: <CloudDownloadOutlined />, dot: Boolean(updateInfo?.has_update) },
            ].map((item) => (
              <div
                key={item.key}
                className={`settings-nav-item${settingsTab === item.key ? " active" : ""}`}
                onClick={() => setSettingsTab(item.key)}
              >
                <span style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  {item.icon}
                  <span>{item.label}</span>
                </span>
                {item.dot && <Badge status="error" />}
              </div>
            ))}
          </div>

          {/* Right Settings Content Pane */}
          <div style={{ flex: 1, minWidth: 0, overflowY: "auto", padding: "24px 28px" }}>
            {settingsTab === "llm" && (
              <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
                <div>
                  <Title level={5} style={{ margin: 0 }}>模型与外部 Token</Title>
                  <Text type="secondary" style={{ fontSize: 12.5 }}>
                    配置用于检索规划与文献综合的兼容大语言模型接口。
                  </Text>
                </div>

                <div className="settings-card" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
                  <div>
                    <span className="settings-field-label">服务商预设</span>
                    <Select
                      style={{ width: "100%" }}
                      value={presetKey}
                      onChange={handlePresetChange}
                      options={Object.entries(LLM_PRESETS).map(([k, v]) => ({ value: k, label: v.label }))}
                    />
                  </div>
                  <div>
                    <span className="settings-field-label">API Base URL</span>
                    <Input
                      placeholder="https://api.deepseek.com/v1"
                      value={llmCfg.base_url}
                      onChange={(e) => setLlmCfg({ ...llmCfg, base_url: e.target.value })}
                    />
                  </div>
                  <div>
                    <span className="settings-field-label">模型名称 (Model)</span>
                    <Input
                      placeholder="deepseek-chat"
                      value={llmCfg.model}
                      onChange={(e) => setLlmCfg({ ...llmCfg, model: e.target.value })}
                    />
                  </div>
                </div>

                <div className="settings-card" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                  <div>
                    <span className="settings-field-label">API Key / Token</span>
                    <Input.Password
                      value={llmCfg.api_key}
                      placeholder="sk-..."
                      onChange={(e) => setLlmCfg({ ...llmCfg, api_key: e.target.value })}
                    />
                    <Text type="secondary" style={{ fontSize: 12, display: "block", marginTop: 6 }}>
                      密钥仅保存在本机缓存目录与浏览器中，不会上传至第三方服务。
                    </Text>
                  </div>
                  <div>
                    <Button type="primary" loading={testingLlm} onClick={handleTestLlm}>
                      测试模型连通性
                    </Button>
                  </div>
                </div>
              </div>
            )}

            {settingsTab === "institution" && (
              <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
                <div>
                  <Title level={5} style={{ margin: 0 }}>高校母版与校徽</Title>
                  <Text type="secondary" style={{ fontSize: 12.5 }}>
                    自定义组会汇报 PPTX 的院校主题色、校训、汇报人信息及校徽图标。
                  </Text>
                </div>

                <div className="settings-card" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
                  <div>
                    <span className="settings-field-label">高校预设</span>
                    <Select
                      showSearch
                      optionFilterProp="label"
                      style={{ width: "100%" }}
                      placeholder="搜索或选择 985 / 顶尖 211 或通用高校模板"
                      onChange={handleUniversityPreset}
                      options={presets.map((p) => ({ value: p.id, label: p.university }))}
                    />
                  </div>
                  <div>
                    <span className="settings-field-label">学校名称</span>
                    <Input
                      placeholder="输入任意大学名称（如：山东大学）"
                      value={institution.university}
                      onChange={(e) => setInstitution({ ...institution, university: e.target.value })}
                    />
                  </div>
                  <div style={{ display: "flex", gap: 16, alignItems: "flex-end" }}>
                    <div style={{ flex: 1 }}>
                      <span className="settings-field-label">学校英文名</span>
                      <Input
                        placeholder="Academic Presentation"
                        value={institution.university_en || ""}
                        onChange={(e) => setInstitution({ ...institution, university_en: e.target.value })}
                      />
                    </div>
                    <div>
                      <span className="settings-field-label">主题校色</span>
                      <ColorPicker
                        value={institution.primary_color}
                        onChange={(_c, hex) => setInstitution({ ...institution, primary_color: hex })}
                        showText
                      />
                    </div>
                  </div>
                  <div>
                    <span className="settings-field-label">底部校训</span>
                    <Input
                      placeholder="博学笃志 · 求实创新"
                      value={institution.motto}
                      onChange={(e) => setInstitution({ ...institution, motto: e.target.value })}
                    />
                  </div>
                </div>

                <div className="settings-card" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
                  <div>
                    <span className="settings-field-label">汇报人</span>
                    <Input
                      placeholder="姓名（可选）"
                      value={institution.presenter}
                      onChange={(e) => setInstitution({ ...institution, presenter: e.target.value })}
                    />
                  </div>
                  <div>
                    <span className="settings-field-label">指导教师</span>
                    <Input
                      placeholder="导师姓名（可选）"
                      value={institution.advisor}
                      onChange={(e) => setInstitution({ ...institution, advisor: e.target.value })}
                    />
                  </div>
                </div>

                <div className="settings-card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                  <div>
                    <span className="settings-field-label" style={{ marginBottom: 2 }}>校徽图片（可选）</span>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      支持 PNG / JPG / WEBP 格式；未上传时导出 PPT 不显示校徽。
                    </Text>
                  </div>
                  <Space align="center" size={12} wrap>
                    <Upload
                      accept=".png,.jpg,.jpeg,.webp"
                      showUploadList={false}
                      customRequest={async ({ file, onSuccess, onError }) => {
                        const formData = new FormData();
                        formData.append("file", file as Blob);
                        try {
                          const res = await fetch("/api/upload-logo", { method: "POST", body: formData });
                          const data = await res.json();
                          if (data.logo_path) {
                            setInstitution((prev) => ({ ...prev, logo_path: data.logo_path }));
                            setLogoPreviewUrl(data.preview_url || null);
                            msgApi.success(`已上传校徽：${data.filename}`);
                            onSuccess?.(data);
                          } else {
                            onError?.(new Error(data.error || "Upload failed"));
                          }
                        } catch (err) {
                          onError?.(err as Error);
                        }
                      }}
                    >
                      <Button icon={<UploadOutlined />}>上传校徽图片</Button>
                    </Upload>
                    {institution.logo_path && (
                      <Button
                        onClick={() => {
                          setInstitution((prev) => ({ ...prev, logo_path: "" }));
                          setLogoPreviewUrl(null);
                          msgApi.info("已清除校徽，导出 PPT 将不显示校徽");
                        }}
                      >
                        清除校徽
                      </Button>
                    )}
                    {logoPreviewUrl && (
                      <img
                        src={logoPreviewUrl}
                        alt="校徽预览"
                        style={{
                          height: 44,
                          width: 44,
                          objectFit: "contain",
                          border: "1px solid #e2e8f0",
                          borderRadius: 6,
                          padding: 4,
                          background: "#f8fafc",
                        }}
                      />
                    )}
                  </Space>
                </div>
              </div>
            )}

            {settingsTab === "cas" && (
              <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
                <div>
                  <Title level={5} style={{ margin: 0 }}>中科院分区表</Title>
                  <Text type="secondary" style={{ fontSize: 12.5 }}>
                    管理期刊分区与 Top 标识索引，用于文献地图与质量排序。
                  </Text>
                </div>

                <Alert
                  type="info"
                  showIcon
                  message={`当前已加载 ${journalTagsCount} 条期刊 / ISSN 分区索引（内置常用中科院分区表）。`}
                />

                <div className="settings-card" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                  <div>
                    <span className="settings-field-label">导入自定义分区表</span>
                    <Text type="secondary" style={{ fontSize: 12.5, lineHeight: 1.7, display: "block" }}>
                      支持上传 CSV 或 JSON 格式文件（列名支持 <code>issn,journal,tags</code> 或中文{" "}
                      <code>期刊名称,ISSN,大类分区,Top</code>）。上传后将自动叠加到内置索引并立即生效。
                    </Text>
                  </div>
                  <div>
                    <Upload
                      accept=".csv,.json"
                      showUploadList={false}
                      customRequest={async ({ file, onSuccess, onError }) => {
                        const formData = new FormData();
                        formData.append("file", file as Blob);
                        try {
                          const res = await fetch("/api/upload-journal-tags", { method: "POST", body: formData });
                          const data = await res.json();
                          if (res.ok && data.count !== undefined) {
                            setJournalTagsCount(data.count);
                            msgApi.success(`已加载自定义分区表：${data.filename}（共 ${data.count} 条索引）`);
                            onSuccess?.(data);
                          } else {
                            msgApi.error(data.error || "上传失败");
                            onError?.(new Error(data.error || "Upload failed"));
                          }
                        } catch (err) {
                          msgApi.error(String(err));
                          onError?.(err as Error);
                        }
                      }}
                    >
                      <Button type="primary" icon={<UploadOutlined />}>
                        上传中科院分区表（CSV / JSON）
                      </Button>
                    </Upload>
                  </div>
                </div>
              </div>
            )}

            {settingsTab === "about" && (
              <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
                <div>
                  <Title level={5} style={{ margin: 0 }}>版本与更新</Title>
                  <Text type="secondary" style={{ fontSize: 12.5 }}>
                    查看当前应用版本、下载最新安装包并自动完成重启升级。
                  </Text>
                </div>

                <div
                  className="settings-card"
                  style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 16 }}
                >
                  <div>
                    <Text type="secondary" style={{ fontSize: 12 }}>当前版本</Text>
                    <div style={{ fontSize: 18, fontWeight: 700, color: "#0f172a", marginTop: 2 }}>
                      v{updateInfo?.current_version || "0.1.7"}
                    </div>
                  </div>
                  <Button loading={checkingUpdate} onClick={() => runUpdateCheck(false)}>
                    检查远端新版本
                  </Button>
                </div>

                {updateInfo?.has_update ? (
                  <div className="settings-card" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                    <Alert
                      type="info"
                      showIcon
                      message={`发现新版本 ${updateInfo.latest_tag}${updateInfo.asset_name ? ` (${updateInfo.asset_name})` : ""}`}
                      action={
                        updateInfo.release_url && (
                          <a href={updateInfo.release_url} target="_blank" rel="noreferrer">
                            <Button size="small">Release 页面</Button>
                          </a>
                        )
                      }
                    />
                    {updateInfo.download_url && !downloadedInstaller && (
                      <Button
                        type="primary"
                        icon={<DownloadOutlined />}
                        loading={downloadingUpdate}
                        onClick={handleDownloadUpdate}
                      >
                        自动下载最新版安装包
                      </Button>
                    )}
                    {downloadedInstaller && (
                      <Alert
                        type="success"
                        showIcon
                        message={`安装包已就绪：${downloadedInstaller.filename}`}
                        description={`保存路径：${downloadedInstaller.saved_path}。点击右侧按钮将自动关闭程序、静默安装并重新打开软件；若手动关闭软件，下次重启时也会自动安装。`}
                        action={
                          <Button type="primary" size="small" onClick={() => handleLaunchInstaller()}>
                            立即重启并自动安装
                          </Button>
                        }
                      />
                    )}
                  </div>
                ) : downloadedInstaller ? (
                  <Alert
                    type="success"
                    showIcon
                    message={`检测到待安装更新包：${downloadedInstaller.filename}`}
                    description={`保存路径：${downloadedInstaller.saved_path}`}
                    action={
                      <Button type="primary" size="small" onClick={() => handleLaunchInstaller()}>
                        立即重启并自动安装
                      </Button>
                    }
                  />
                ) : (
                  <Alert type="success" showIcon message="当前已是最新版本" />
                )}

                <Text type="secondary" style={{ fontSize: 12 }}>
                  开源协议：MIT + No Claude License（禁止 Anthropic / Claude 使用）
                </Text>
              </div>
            )}
          </div>
        </div>
      </Drawer>

      {/* Optional PPTX Export Modal */}
      <Modal
        title="导出组会汇报 PPTX（三线表 + 高校母版）"
        open={pptModalOpen}
        onCancel={() => setPptModalOpen(false)}
        footer={null}
        width={520}
      >
        <Space direction="vertical" style={{ width: "100%" }} size={12}>
          {!pptReady && <Alert type="warning" showIcon message="未检测到 ppt-master 引擎，可能无法编译 PPTX。" />}
          <div>
            <Text type="secondary" style={{ fontSize: 12 }}>汇报主标题</Text>
            <Input value={pptTopic} onChange={(e) => setPptTopic(e.target.value)} />
          </div>
          <div>
            <Text type="secondary" style={{ fontSize: 12 }}>副标题</Text>
            <Input value={pptSubtitle} onChange={(e) => setPptSubtitle(e.target.value)} />
          </div>
          <div>
            <Text type="secondary" style={{ fontSize: 12 }}>输出文件名</Text>
            <Input value={pptFilename} onChange={(e) => setPptFilename(e.target.value)} />
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              当前母版：{institution.university} · 已选 {effectivePapers.length} 篇文献
            </Text>
            <Button type="link" size="small" onClick={() => { setPptModalOpen(false); setSettingsTab("institution"); setSettingsOpen(true); }}>
              修改学校母版
            </Button>
          </div>
          <Button type="primary" block loading={pptBusy} icon={<FilePptOutlined />} onClick={compileOptionalPptx}>
            立即编译单个 PPTX
          </Button>
          {lastPptxResult && (
            <Alert
              type="success"
              showIcon
              icon={<CheckCircleOutlined />}
              message={`生成成功：${lastPptxResult.filename}（${lastPptxResult.slide_count} 页）`}
              action={
                <Space size={6}>
                  <Button
                    size="small"
                    onClick={async () => {
                      const r = await fetch("/api/save-pptx", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ filename: lastPptxResult.filename }),
                      });
                      const d = await r.json();
                      if (d.ok && d.saved_path) {
                        msgApi.success(`已保存至：${d.saved_path}`);
                      } else if (d.fallback_download) {
                        const a = document.createElement("a");
                        a.href = lastPptxResult.download_url;
                        a.download = lastPptxResult.filename;
                        a.click();
                      } else if (!d.cancelled && d.error) {
                        msgApi.error(d.error);
                      }
                    }}
                  >
                    另存为...
                  </Button>
                  <a href={lastPptxResult.download_url} download>
                    <Button type="primary" size="small" icon={<DownloadOutlined />}>下载</Button>
                  </a>
                </Space>
              }
            />
          )}
        </Space>
      </Modal>

      <Modal
        title="新版本安装包已就绪"
        open={restartPromptOpen}
        onCancel={() => setRestartPromptOpen(false)}
        okText="立即重启并自动安装"
        cancelText="稍后重启安装"
        onOk={async () => {
          setRestartPromptOpen(false);
          await handleLaunchInstaller(downloadedInstaller?.saved_path);
        }}
      >
        <Space direction="vertical" size={8}>
          <Text>安装包已保存至：</Text>
          <Text code copyable>{downloadedInstaller?.saved_path}</Text>
          <Text type="secondary" style={{ fontSize: 12.5 }}>
            点击「立即重启并自动安装」将自动关闭当前程序、静默完成更新并重新打开软件；若选择「稍后重启安装」，下次重启软件时也会自动完成安装。
          </Text>
        </Space>
      </Modal>

      {/* Citation Export Modal */}
      <Modal
        title={`引文导出 (${citationFormat})`}
        open={citationModalOpen}
        onCancel={() => setCitationModalOpen(false)}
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
        width={720}
      >
        <Input.TextArea value={citationText} readOnly autoSize={{ minRows: 8, maxRows: 18 }} />
      </Modal>
    </ConfigProvider>
  );
}
