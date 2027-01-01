export type NavSection = 'chat' | 'workspace' | 'agents' | 'research' | 'media' | 'settings';
export type RoutingMode = 'all' | 'free_only' | 'local_only';
export type PerformanceMode = 'normal' | 'efficient' | 'ultra';

export interface SessionInfo {
  csrf_token: string;
  app: string;
  data_dir: string;
  loopback_only: boolean;
  cloud_mode?: boolean;
  auth_required: boolean;
  sandbox: {
    enabled: boolean;
    docker_installed: boolean;
    docker_daemon_running: boolean;
    available: boolean;
    reason: string;
  };
  active_project: ProjectInfo | null;
}

export interface ProjectInfo {
  id: string;
  name: string;
  root_path: string;
  is_active?: boolean;
  created_at?: string;
}

export interface Personality {
  id: string;
  label: string;
  tagline: string;
  tint_hue: number;
}

export interface Preferences {
  default_personality: string;
  routing_mode: RoutingMode;
  user_instructions: string;
  role_overrides: Record<string, [string, string]>;
  require_hosted_confirmation: boolean;
}

export interface ProviderStatus {
  id: string;
  label: string;
  configured: boolean;
  local: boolean;
  hosted_disclosure_required: boolean;
  secret_source: string;
  endpoint_host: string;
  verification_status: string;
  last_error: string | null;
  supports_oauth_pkce: boolean;
  note: string;
}

export type HealthState = 'live' | 'unverified' | 'cooldown' | 'dead';

export interface ScoreBreakdown {
  capability: number;
  eval: number;
  health: number;
  fit: number;
}

export interface ProviderHealthSummary {
  provider: string;
  total: number;
  live: number;
  unverified: number;
  cooldown: number;
  dead: number;
  circuit_open: boolean;
  circuit_error: string | null;
}

export interface RankedModel {
  provider: string;
  id: string;
  display_name: string;
  local: boolean;
  is_free: boolean | null;
  context_length: number | null;
  supports_tools: boolean | null;
  supports_vision: boolean | null;
  input_price_per_m: number | null;
  output_price_per_m: number | null;
  capabilities_known: boolean;
  rank: number;
  heuristic_score: number;
  reasons: string[];
  observed_runs: number;
  success_rate: number | null;
  avg_latency_ms: number | null;
  health_state?: HealthState;
  cooldown_until?: string | null;
  last_error_kind?: string | null;
  tier?: string;
  ttft_ms?: number | null;
  tps?: number | null;
  eval_score_pct?: number | null;
  eval_infra_error?: boolean;
  is_utility?: boolean;
  strength_rank?: number;
  strength_score?: number;
  score_breakdown?: ScoreBreakdown;
}

export interface ConversationSummary {
  id: string;
  title: string;
  personality: string;
  provider: string;
  model: string;
  system_instructions: string;
  message_count: number;
  attachment_count: number;
  created_at: string;
  updated_at: string;
}

export interface WorkTraceTool {
  tool: string;
  status: string;
  summary: string;
}

export interface WorkTraceWorker {
  role: string;
  subtask: string;
  status: string;
  latency_ms?: number | null;
}

export interface WorkTrace {
  difficulty?: string;
  performance_mode?: string;
  tools?: WorkTraceTool[];
  squad?: WorkTraceWorker[];
  vision_images?: number;
  memory_saved?: boolean;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  provider_used?: string | null;
  model_used?: string | null;
  role_agent?: string | null;
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
  total_tokens?: number | null;
  cost_usd?: number | null;
  latency_ms?: number | null;
  status: string;
  error_message?: string | null;
  work_trace?: WorkTrace | null;
  hosted_disclosed?: boolean;
  created_at?: string;
}

export interface AttachmentMeta {
  id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  is_image?: boolean;
}

export interface MemoryItem {
  id: string;
  category: string;
  source: string;
  content: string;
  tags: string[];
  score?: number;
  has_vector?: boolean;
  updated_at?: string;
}

export interface BenchmarkTaskResult {
  task: string;
  label: string;
  passed: boolean;
  score: number;
  latency_ms: number;
  ttft_ms?: number | null;
  detail: string;
}

export interface BenchmarkResult {
  provider: string;
  model: string;
  score_pct: number;
  passed_count: number;
  total_tasks: number;
  avg_latency_ms: number | null;
  avg_ttft_ms: number | null;
  avg_tps?: number | null;
  infra_error?: boolean;
  error_kind?: string | null;
  error_label?: string | null;
  suite_version?: number;
  tasks: BenchmarkTaskResult[];
  updated_at?: string;
}

export interface ProbeRunResult {
  probed_count: number;
  live_count: number;
  cooldown_count: number;
  dead_count: number;
  scanned_keys?: string[];
  skipped_keys?: string[];
  blocked_buckets?: string[];
  total_catalog?: number;
  remaining_count?: number;
  provider_health?: ProviderHealthSummary[];
  results: Array<{
    provider: string;
    model: string;
    ok: boolean;
    health_state: HealthState;
    error_kind: string | null;
    latency_ms: number;
    ttft_ms: number | null;
    detail: string;
  }>;
}

export interface CloudSandboxStatus {
  configured: boolean;
  provider: string;
  reason: string;
}

export interface AuthStatus {
  signed_in: boolean;
  user: { id: string; email: string; display_name: string } | null;
  owner_mode: string;
  byok_vault_available: boolean;
  byok_vault_reason: string;
}

export interface ConversationDetail extends ConversationSummary {
  messages: ChatMessage[];
  attachments: AttachmentMeta[];
}

export interface TreeEntry {
  path: string;
  name: string;
  type: 'dir' | 'file';
  size: number;
  depth: number;
}

export interface WorkspaceFile {
  path: string;
  content: string;
  sha256: string;
  size: number;
  language: string;
}

export interface FileRevisionItem {
  id: string;
  path: string;
  sha256_before: string | null;
  sha256_after: string;
  reason: string;
  has_backup: boolean;
  created_at: string;
}

export interface RoleSpec {
  id: string;
  label: string;
  tagline: string;
  tint_hue: number;
  allowed_tools: string[];
}

export interface BrainPackExample {
  input: string;
  output: string;
}

export interface RoleBrainPack {
  role: string;
  label: string;
  tagline: string;
  tint_hue: number;
  custom_instructions: string;
  examples: BrainPackExample[];
  lessons: string[];
  updated_at: string | null;
}

export interface ProviderConfig {
  custom_openai_base_url: string;
  custom_openai_name: string;
  cloudflare_account_id: string;
}

export interface AgentRoleRun {
  id: string;
  role: string;
  status: string;
  provider_used: string | null;
  model_used: string | null;
  output: Record<string, unknown>;
  error_message: string | null;
  latency_ms: number | null;
}

export interface ProposedEdit {
  role: string;
  path: string;
  content: string;
  rationale: string;
  destructive: boolean;
  sha256_before: string | null;
  diff: string;
  valid: boolean;
  validation_error: string | null;
}

export interface AgentTask {
  id: string;
  title: string;
  goal: string;
  status: string;
  plan: string[];
  proposed_edits: ProposedEdit[];
  conflicts: Array<{ path: string; count: number; roles: string[]; message: string }>;
  inspected_files: Array<{ path: string; sha256?: string; error?: string }>;
  outcome_summary: string;
  error_message: string | null;
  role_runs: AgentRoleRun[];
  created_at: string;
}

export interface ApprovalItem {
  id: string;
  kind: string;
  target_id: string;
  summary: string;
  payload: Record<string, unknown>;
  destructive: boolean;
  status: string;
  decided_at: string | null;
  created_at: string;
}

export interface SandboxAction {
  action_key: string;
  runtime: string;
  label: string;
  rendered_command: string;
}

export interface SandboxRun {
  id: string;
  action_key: string;
  rendered_command: string;
  status: string;
  exit_code: number | null;
  stdout: string;
  stderr: string;
  timed_out: boolean;
  duration_ms: number | null;
  created_at: string;
}

export interface ResearchSource {
  id: string;
  url: string;
  title: string;
  excerpt: string;
  fetched_status: string;
  retrieved_at: string;
}

export interface ResearchRun {
  id: string;
  query: string;
  provider: string;
  status: string;
  summary: string;
  error_message: string | null;
  sources: ResearchSource[];
  created_at?: string;
}

export interface MediaJob {
  id: string;
  kind: string;
  provider: string;
  prompt: string;
  status: string;
  result_url: string | null;
  error_message: string | null;
  created_at?: string;
}

export interface IntegrationItem {
  id: string;
  label: string;
  configured: boolean;
  status: string;
  detail: string;
  requires_approval: boolean;
}

export interface McpServerItem {
  id?: string;
  name: string;
  transport: string;
  endpoint: string;
  requires_approval: boolean;
  auto_launch: boolean;
  status: string;
  tools: unknown[];
  last_error?: string | null;
}
