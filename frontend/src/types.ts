export type ProviderKind = "openai_compatible" | "anthropic" | "gemini";

export interface LLMConfig {
  provider: ProviderKind;
  base_url: string;
  model: string;
  api_key: string;
}

export interface InstitutionConfig {
  university: string;
  university_en?: string;
  primary_color: string;
  motto: string;
  presenter: string;
  advisor: string;
  contact: string;
  logo_path: string | null;
}

export interface UniversityPreset {
  id: string;
  university: string;
  university_en: string;
  primary_color: string;
  motto: string;
  logo_path: string | null;
}

export interface Paper {
  doi?: string;
  arxiv_id?: string;
  openalex_id?: string;
  title: string;
  authors?: { name: string }[];
  year?: number;
  venue?: string;
  is_open_access?: boolean;
  citation_count?: number;
  abstract?: string;
}

export interface ToolTrace {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
  summary?: string;
  done: boolean;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  tools?: ToolTrace[];
  pptxPath?: string;
}

export interface ResearchSession {
  id: string;
  title: string;
  updatedAt: number;
  messages: ChatMessage[];
  papers: Paper[];
}

export type ResearchMode = "fast" | "deep";

export interface SubQueryPlan {
  id: string;
  name: string;
  query: string;
  enabled: boolean;
}

export interface MapPaperNode {
  id: string;
  doi?: string | null;
  arxiv_id?: string | null;
  openalex_id?: string | null;
  title: string;
  short_title: string;
  authors: string[];
  year?: number | null;
  venue?: string | null;
  cas_tier?: string | null;
  citation_count?: number | null;
  is_open_access: boolean;
  pdf_url?: string | null;
  abstract?: string | null;
  quality_score: number;
  branch_id: string;
  journal_tags: string[];
}

export interface MapBranch {
  id: string;
  name: string;
  query: string;
  gap_note: string;
  papers: MapPaperNode[];
  total_matched: number;
}

export interface CrossLink {
  source_paper_id: string;
  target_paper_id: string;
  label: string;
}

export interface LandscapeMapData {
  topic: string;
  year_from: number;
  year_to: number;
  mode: ResearchMode;
  total_candidates: number;
  branches: MapBranch[];
  links: CrossLink[];
}

export interface ResearchRun {
  run_id: string;
  topic: string;
  mode: ResearchMode;
  year_from: number;
  year_to: number;
  stage: string;
  queries: SubQueryPlan[];
  landscape_map: LandscapeMapData | null;
  selected_paper_ids: string[];
  synthesis_markdown?: string | null;
  warnings: string[];
  created_at: number;
  updated_at: number;
}

export interface ResearchRunSummary {
  run_id: string;
  topic: string;
  mode: ResearchMode;
  stage: string;
  updated_at: number;
}
