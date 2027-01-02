/** Answers of our API. The names match the Python models. */

export interface Me {
  user_id: string;
  email: string;
  name: string;
  organization_id: string;
  organization_name: string;
  role: string;
  permissions: string[];
}

export interface Organization {
  id: string;
  name: string;
}

export interface Project {
  id: string;
  name: string;
}

/** Who can read a document. Nothing else gives access, not even being an admin. */
export const READERS = {
  organization: "Everybody in the organization",
  project: "People in the project",
  people: "Uploader and chosen people",
};

export interface Document {
  id: string;
  project_id: string;
  name: string;
  size_bytes: number;
  created_at: string;
  access: keyof typeof READERS;
}

/** Money arrives as text, because a JavaScript number cannot hold every amount exactly. */
export interface UsageLine {
  name: string;
  calls: number;
  tokens: number;
  cost_usd: string;
}

export interface Usage {
  month_start: string;
  resets_at: string;
  status: "ok" | "warning" | "blocked";
  budget_usd: string;
  spent_usd: string;
  estimated_usd: string;
  calls: number;
  by_model: UsageLine[];
  by_feature: UsageLine[];
  by_day: { day: string; calls: number; cost_usd: string }[];
}

export interface Model {
  name: string;
  provider: string;
}

export interface Member {
  user_id: string;
  name: string;
  email: string;
  role: string;
  joined_at: string;
}

export interface Role {
  id: string;
  name: string;
  built_in: boolean;
  permissions: string[];
}

export interface Permission {
  name: string;
  description: string;
}

export interface Invite {
  id: string;
  email: string;
  role: string;
  invited_by: string;
  expires_at: string;
}

export interface JoinRequest {
  id: string;
  email: string;
  email_verified: boolean;
  name: string;
  has_account: boolean;
  created_at: string;
}

export interface JoinLink {
  token: string | null;
  created_at: string | null;
}

/** "full" also records what people ask and what the model answers. */
export interface TraceMode {
  trace_content_mode: "full" | "metadata";
  is_default: boolean;
}
