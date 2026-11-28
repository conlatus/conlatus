export interface CandidateListItem {
  id: string;
  candidate_name: string;
  candidate_email: string;
  role_title: string;
  company_name: string;
  status: "completed" | "in-progress" | "pending";
  overall_score: number | null;
  recommendation: string | null;
  human_decision: "hired" | "rejected" | "next_round" | "under_review" | null;
  token: string;
  created_at: string;
  completed_at: string | null;
}

export interface CriterionBreakdown {
  score: number;
  weight: number;
  weighted_score: number;
  evidence_count: number;
  description?: string;
}

export interface TranscriptTurn {
  id: string;
  speaker: "interviewer" | "candidate";
  message: string;
  timestamp: string;
  audio_url?: string | null;
}

export interface CandidateDetailResponse {
  id: string;
  candidate_name: string;
  candidate_email: string;
  role_title: string;
  company_name: string;
  status: "completed" | "in-progress" | "pending";
  token: string;
  created_at: string;
  completed_at: string | null;

  report_id?: string | null;
  overall_score: number | null;
  recommendation: string | null;
  summary: string | null;
  rubric_breakdown: Record<string, CriterionBreakdown> | null;
  synthesis_details: {
    strengths?: string[];
    growth_areas?: string[];
    communication?: string;
    flags?: string[];
    integrity_telemetry?: {
      integrity_score?: number;
      total_events?: number;
      critical_events?: number;
      medium_events?: number;
      low_events?: number;
      events_summary?: Array<{
        event_type: string;
        severity: string;
        duration_seconds: number;
        timestamp?: string | null;
      }>;
    };
  } | null;
  human_decision: string | null;
  human_notes: string | null;

  transcripts: TranscriptTurn[];
}

export interface DashboardAlert {
  id: string;
  type: "warning" | "info" | "success" | "alert";
  title: string;
  message: string;
  timestamp: string;
}

export interface AdminOverviewResponse {
  total_interviews: number;
  completed_interviews: number;
  in_progress_interviews: number;
  pending_interviews: number;
  average_score: number;
  pass_rate: number;
  recent_candidates: CandidateListItem[];
  alerts: DashboardAlert[];
}

export interface AdminSettingsPayload {
  model_provider: string;
  model_name: string;
  default_duration: number;
  rubric_threshold: number;
  company_name: string;
  company_logo?: string | null;
  recruiter_email?: string | null;
  email_notifications: boolean;
  alert_on_finish: boolean;
  groq_api_key_configured: boolean;
  anthropic_api_key_configured: boolean;
  openai_api_key_configured: boolean;
}

export { API_BASE_URL } from "./config";
import { apiUrl } from "./config";

const DEFAULT_TIMEOUT_MS = 20_000;

export class ApiError extends Error {
  readonly status: number;
  readonly detail?: string;

  constructor(message: string, status: number, detail?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function getAuthHeaders(): HeadersInit {
  let token: string | null = null;
  if (typeof window !== "undefined") {
    token = localStorage.getItem("access_token") || localStorage.getItem("admin_token");
    if (!token) {
      // Fallback: the server also sets an HttpOnly cookie, which `fetch` with
      // credentials: "include" sends automatically.
      const match = document.cookie.match(new RegExp("(^| )auth_token=([^;]+)"));
      if (match) token = match[2];
    }
  }

  return {
    "Content-Type": "application/json",
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
}

export function handleAuthError(res: Response) {
  if (res.status === 401 && typeof window !== "undefined") {
    localStorage.removeItem("access_token");
    localStorage.removeItem("admin_token");
    document.cookie = "auth_token=; expires=Thu, 01 Jan 1970 00:00:00 UTC; path=/;";

    if (
      window.location.pathname.startsWith("/admin") &&
      !window.location.pathname.startsWith("/admin/login")
    ) {
      const redirectUrl = `/admin/login?redirect=${encodeURIComponent(window.location.pathname)}`;
      window.location.href = redirectUrl;
    }
  }
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  options: { timeoutMs?: number } = {},
): Promise<T> {
  // In-flight calls must not hang the UI: abort after the timeout budget.
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), options.timeoutMs ?? DEFAULT_TIMEOUT_MS);

  let res: Response;
  try {
    res = await fetch(apiUrl(path), {
      credentials: "include",
      ...init,
      headers: { ...getAuthHeaders(), ...(init.headers ?? {}) },
      signal: controller.signal,
    });
  } catch (err) {
    if ((err as Error).name === "AbortError") {
      throw new ApiError("Request timed out. Please check your connection and retry.", 408);
    }
    throw new ApiError("Network error. Please check your connection.", 0);
  } finally {
    clearTimeout(timeout);
  }

  if (!res.ok) {
    handleAuthError(res);
    let detail: string | undefined;
    try {
      const body = await res.json();
      detail = typeof body?.detail === "string" ? body.detail : undefined;
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(detail || `Request failed (${res.status})`, res.status, detail);
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export function fetchAdminOverview(): Promise<AdminOverviewResponse> {
  return request<AdminOverviewResponse>("/admin/overview");
}

export function fetchCandidates(search?: string, status?: string): Promise<CandidateListItem[]> {
  const params = new URLSearchParams();
  if (search && search.trim()) params.set("search", search.trim());
  if (status && status !== "all") params.set("status", status);
  const qs = params.toString();
  return request<CandidateListItem[]>(`/admin/candidates${qs ? `?${qs}` : ""}`);
}

export function fetchCandidateDetail(id: string): Promise<CandidateDetailResponse> {
  return request<CandidateDetailResponse>(`/admin/candidates/${id}`);
}

export function submitCandidateDecision(
  id: string,
  decision: string,
  notes?: string,
): Promise<{ status: string; human_decision: string; human_notes: string }> {
  return request(`/admin/candidates/${id}/decision`, {
    method: "POST",
    body: JSON.stringify({ decision, notes }),
  });
}

export function retriggerCandidateReport(id: string): Promise<{ status: string; report_id?: string }> {
  return request(`/admin/candidates/${id}/retrigger`, { method: "POST" });
}

export function fetchAdminSettings(): Promise<AdminSettingsPayload> {
  return request<AdminSettingsPayload>("/admin/settings");
}

export function updateAdminSettings(payload: AdminSettingsPayload): Promise<AdminSettingsPayload> {
  return request<AdminSettingsPayload>("/admin/settings", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
