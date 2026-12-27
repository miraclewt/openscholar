# OpenScholar MCP

面向泛学科研究生的开源学术论文检索与引文核验 MCP Server。零 API Key 开箱即用，聚合 **OpenAlex、Crossref（内置 MDPI / IEEE / Elsevier / Springer 等出版商过滤）、arXiv、Europe PMC 与 Unpaywall**，提供多源并发检索、DOI/标题去重、滚雪球引用追踪、真实引文导出（BibTeX / RIS / GB/T 7714 / APA）、合法开放获取全文定位与期刊信息查询。

An open-source, cross-disciplinary Model Context Protocol (MCP) server for graduate students. Works zero-config out of the box by aggregating **OpenAlex, Crossref (with built-in publisher filters including MDPI `10.3390`), arXiv, Europe PMC, and Unpaywall** — with deduplication, citation snowballing, verified citation export, OA full-text lookup, and journal info lookup.

---

## 核心特性 / Features

- **零配置泛学科覆盖 (Zero-Config First)**：默认无需任何 Key 即可检索 2.5 亿+ 文献，覆盖理工、生医、经管与人文社科。
- **反爬友好与合规数据源**：不硬爬 Google Scholar 或出版商网页，通过 Crossref 前缀过滤（如 MDPI `10.3390`）与 OpenAlex 机构过滤稳定获取元数据。
- **防爆上下文设计**：`search_papers` 返回精简摘要字段，避免撑爆大模型 Token；需要完整摘要与 OA 链接时再调用 `get_paper_detail`。
- **防幻觉引文导出**：所有 BibTeX / RIS / GB/T 7714 / APA 引文均基于 Crossref / OpenAlex 真实元数据生成。
- **高可靠工程治理**：本地 SQLite TTL 缓存、分源异步限流、指数退避重试、单源故障优雅降级、自动继承系统代理环境变量。
- **合规期刊标签扩展**：支持用户自行挂载本地 CSV/JSON 期刊标签表（如 CCF 分级、自建分区、预警提示），仓库本体不打包受版权争议的商业榜单。

---

## 快速开始 / Quickstart

### 方式一：本地开发运行（推荐当前 v0.1）

需要安装 [`uv`](https://docs.astral.sh/uv/)（Python 3.11+ 会自动管理）：

```bash
git clone https://github.com/openscholar-mcp/openscholar-mcp.git
cd openscholar-mcp
uv sync
uv run openscholar-mcp --help
```

### 方式二：发布至 PyPI 后使用 `uvx` 零安装启动

```bash
uvx openscholar-mcp
```

---

## 客户端配置示例 / MCP Client Configuration

### Cherry Studio / Claude Desktop / Cursor / Antigravity

使用本地源码目录运行：

```json
{
  "mcpServers": {
    "openscholar": {
      "command": "uv",
      "args": [
        "--directory",
        "C:/Users/YourName/Desktop/openscholar-mcp",
        "run",
        "openscholar-mcp"
      ],
      "env": {
        "OPENSCHOLAR_EMAIL": "your.name@university.edu"
      }
    }
  }
}
```

发布后使用 `uvx` 零安装运行：

```json
{
  "mcpServers": {
    "openscholar": {
      "command": "uvx",
      "args": ["openscholar-mcp"],
      "env": {
        "OPENSCHOLAR_EMAIL": "your.name@university.edu"
      }
    }
  }
}
```

### 课题组共享模式（Streamable HTTP）

```bash
uv run openscholar-mcp --transport streamable-http --host 127.0.0.1 --port 8000
```

---

## 内置 MCP Tools 与 Prompts

### 9 个核心 Tools

| Tool | 说明 |
| :--- | :--- |
| `search_papers` | 多源并发检索与 DOI/标题去重，支持 `publisher`（如 `"MDPI"`）、`journal`（期刊名或 ISSN）、年份、最低被引、仅 OA、排序与 `limit` 过滤，返回精简列表。 |
| `get_paper_detail` | 按 DOI / OpenAlex ID / arXiv ID / PMID / PMCID 获取单篇完整信息（含完整摘要、全部作者与机构、卷期页码、OA 链接与自定义期刊标签）。 |
| `explore_citations` | 滚雪球文献溯源：支持 `references`（参考文献）、`citations`（施引文献）、`related`（相关论文）。 |
| `export_citations` | 基于真实元数据批量导出 `bibtex` / `ris` / `gbt7714` / `apa` 格式引文。 |
| `get_open_access_fulltext` | 通过 Unpaywall、arXiv、Europe PMC 与 OpenAlex 定位合法免费 OA PDF / HTML / XML 链接。 |
| `lookup_journal` | 按期刊名或 ISSN 查询出版商、是否全 OA、发文量、总被引、2 年平均被引率、h-index 及本地自定义标签。 |
| `prepare_meeting_dossier` | 汇总核验文献、合法 OA PDF 正文摘录（基于 MIT/BSD `pypdf`）、文献对比表与核验引文（默认纯内存执行，不在本地残留过程文件）。 |
| `generate_meeting_pptx` | 基于极简单主色学术模板（`grant_defense` 换肤 + 白灰底 + 校徽/校训/封面/目录/章节/原生表格/致谢封底），在临时目录编译后**只输出唯一一个 `.pptx` 文件**（无中间过程文件残留）。 |
| `compile_meeting_pptx` | 将任意自定义 `svg_output/*.svg` 项目目录通过 `ppt-master` 编译为原生可编辑 `.pptx`。 |

### 3 个科研 Prompts

| Prompt | 说明 |
| :--- | :--- |
| `literature_review` | 引导 Agent 按「宽检 → 高被引/近3年筛选 → 滚雪球溯源 → 输出综述框架与真实 BibTeX」流程执行文献综述。 |
| `verify_bibliography` | 逐条核验用户粘贴的参考文献列表，纠正虚假 DOI、作者、年份或期刊名。 |
| `group_meeting_ppt` | 一条龙引导「论文检索 → `prepare_meeting_dossier` → 大纲规划 → `generate_meeting_pptx`」产出组会 PPT。 |

---

## 接入 `hugohe3/ppt-master` 生成原生可编辑组会 PPT

本项目将 [`hugohe3/ppt-master`](https://github.com/hugohe3/ppt-master) 作为可插拔外部引擎接入（核心均为 MIT 协议；PDF 提取默认使用 MIT/BSD `pypdf`，避免引入 AGPL 依赖 `PyMuPDF`）：

```bash
# 1. 克隆 ppt-master 到 engines/ppt-master（或通过 OPENSCHOLAR_PPT_MASTER_DIR 指定其他路径）
git clone --depth 1 https://github.com/hugohe3/ppt-master.git engines/ppt-master

# 2. 安装可选 PPT 与 PDF 提取依赖
uv sync --extra ppt
```

---

## 环境变量 / Environment Variables

| 变量名 | 必填 | 说明 |
| :--- | :---: | :--- |
| `OPENSCHOLAR_EMAIL` | 否 | 强烈建议填写：开启 Crossref/OpenAlex 高速通道（Polite Pool）及 **Unpaywall** OA PDF 查找。 |
| `OPENSCHOLAR_OPENALEX_API_KEY` | 否 | 免费 OpenAlex API Key，将每日免费调用额度提升 10 倍。 |
| `OPENSCHOLAR_PROXY` | 否 | 代理地址（如 `http://127.0.0.1:7890`）；未设置时自动读取系统 `HTTP_PROXY` / `HTTPS_PROXY`。 |
| `OPENSCHOLAR_JOURNAL_TAGS_PATH` | 否 | 本地自定义期刊标签 CSV 或 JSON 文件路径。 |
| `OPENSCHOLAR_CACHE_DIR` | 否 | SQLite 缓存目录，默认 `~/.cache/openscholar-mcp`。 |
| `OPENSCHOLAR_SEARCH_CACHE_TTL_SECONDS` | 否 | 搜索缓存有效期（秒），默认 `86400`（24h）。 |
| `OPENSCHOLAR_DETAIL_CACHE_TTL_SECONDS` | 否 | 详情/期刊缓存有效期（秒），默认 `604800`（7d）。 |
| `OPENSCHOLAR_REQUEST_TIMEOUT_SECONDS` | 否 | 单次请求超时（秒），默认 `15.0`。 |

> **提示（校园网 / 共享出口 IP）**：OpenAlex 无 Key 搜索按出口 IP 共享每日小额度，在高校校园网或代理节点上可能遇到 `HTTP 429`。建议免费注册 OpenAlex 账号（无需绑卡）并配置 `OPENSCHOLAR_OPENALEX_API_KEY`，即可获得约 1,000 次/天个人额度；未配置时系统也会自动降级到 **Crossref（含 `/journals`）/ arXiv / Europe PMC** 继续工作。

### 自定义本地期刊标签表 (`journals.csv` / `journals.json`)

CSV 格式示例（表头固定为 `issn,journal,tags`，多标签用分号 `;` 或竖线 `|` 分隔）：

```csv
issn,journal,tags
1996-1073,Energies,JCR Q3;MDPI;OA
0028-0836,Nature,JCR Q1;Top
```

JSON 格式示例：

```json
{
  "1996-1073": ["JCR Q3", "MDPI", "OA"],
  "0028-0836": ["JCR Q1", "Top"]
}
```

---

## 路线图 / Roadmap

- **v0.1（当前）**：OpenAlex + Crossref（含 MDPI 过滤）+ arXiv + Europe PMC + Unpaywall、缓存限流、去重融合、引文导出、离线单测。
- **v0.2**：Semantic Scholar、DOAJ、可选 BYOK（Springer Nature / IEEE Xplore / Google Scholar via SerpApi）。
- **v0.3**：自有 Web / Tauri 桌面科研客户端（支持接入外部大模型 Token：DeepSeek / OpenAI / Claude / Gemini / Ollama）与 Zotero 对接。

---

## License

MIT + No Claude License (see [LICENSE](LICENSE)).
