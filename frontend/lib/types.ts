/**
 * Hand-maintained subset of docs/openapi.json (contract v1.4.0).
 * To regenerate the full spec as types: `npm run gen:types` -> types/api.ts
 * All money values arrive as fixed-point decimal strings, e.g. "125000.00".
 */

export type Role = "owner" | "admin" | "viewer";

export interface UserPublic {
  id: string;
  email: string;
  full_name?: string | null;
  business_id: string;
  role: Role | string;
}

export interface Token {
  access_token: string;
  token_type?: string;
}

/* ---------- Pagination ---------- */
export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
  has_more?: boolean;
}

/* ---------- Financial summary ---------- */
export type PeriodPreset =
  | "last_30_days"
  | "this_month"
  | "last_month"
  | "this_quarter"
  | "last_quarter"
  | "this_fy"
  | "last_fy"
  | "ytd"
  | "custom";

export interface FinancialSummary {
  business: { id: string; name: string; currency: string };
  period: { label: string; date_from: string; date_to: string; as_of: string; days: number };
  kpis?: {
    total_inflow?: string;
    total_outflow?: string;
    net_cash_flow?: string;
    total_expenses?: string;
    transaction_count?: number;
  } | null;
  cash?: {
    total_cash_balance?: string;
    accounts?: { id: string; name: string; account_type: string; current_balance: string }[];
  } | null;
  receivables?: {
    total_outstanding?: string;
    overdue_amount?: string;
    overdue_count?: number;
    open_invoice_count?: number;
  } | null;
  expenses?: { top_categories?: { category: string; amount: string; share_pct: string }[] } | null;
  comparison?: {
    net_cash_flow_change_abs: string;
    net_cash_flow_change_pct?: string | null;
    inflow_change_pct?: string | null;
    outflow_change_pct?: string | null;
  } | null;
  meta: {
    computed_by: string;
    generated_at: string;
    data_coverage?: Record<string, unknown>;
    warnings?: string[];
  };
}

export interface DataRangeSummary {
  min_date?: string | null;
  max_date?: string | null;
  count?: number;
}
export interface DataRange {
  transactions: DataRangeSummary;
  invoices: DataRangeSummary;
  expenses: DataRangeSummary;
}

/* ---------- Records ---------- */
export interface Transaction {
  id: string;
  transaction_date: string;
  transaction_type: "inflow" | "outflow" | string;
  amount: string;
  currency: string;
  description?: string | null;
  category?: string | null;
  counterparty?: string | null;
  reference?: string | null;
  source_dataset?: string | null;
}
export interface TransactionPage extends Page<Transaction> {
  totals?: { count: number; inflow_total?: string; outflow_total?: string; net?: string } | null;
}

export interface Invoice {
  id: string;
  invoice_number: string;
  invoice_date: string;
  due_date: string;
  amount_total: string;
  amount_paid: string;
  currency: string;
  status: string;
  payment_date?: string | null;
  customer_name?: string | null;
  outstanding_amount?: string;
}

export interface Expense {
  id: string;
  expense_date: string;
  category: string;
  amount: string;
  currency: string;
  description?: string | null;
  payment_method?: string | null;
  is_recurring: boolean;
  vendor_name?: string | null;
}
export interface ExpensePage extends Page<Expense> {
  totals?: { count: number; total_amount?: string } | null;
}

/* ---------- Imports ---------- */
export type ImportType = "transactions" | "invoices" | "expenses";

export interface TemplateColumn {
  name: string;
  required: boolean;
  type: string;
  description: string;
  aliases?: string[];
}
export interface ImportTemplate {
  import_type: string;
  columns: TemplateColumn[];
  example?: Record<string, string>;
  [k: string]: unknown;
}

export interface RowError {
  row_number: number;
  field?: string | null;
  code: string;
  message: string;
}

export interface ImportResult {
  batch_id: string;
  import_type: string;
  status: "processing" | "completed" | "completed_with_errors" | "failed" | string;
  source_dataset: string;
  original_filename?: string | null;
  total_rows?: number;
  inserted_rows?: number;
  duplicate_rows?: number;
  error_rows?: number;
  warnings?: string[];
  errors?: RowError[];
  started_at?: string | null;
  completed_at?: string | null;
}

/* ---------- Chat ---------- */
export interface ChatResponse {
  summary: string;
  evidence?: unknown[];
  caveats?: string[];
  recommendations?: string[];
  missing_parts?: string[];
  report_type?: string;
  currency?: string;
}

export interface ChatStatus {
  graph_available: boolean;
  llm_configured: boolean;
  limits: Record<string, unknown>;
}

export interface ConversationListItem {
  id: string;
  title: string;
  message_count: number;
  is_archived: boolean;
  last_message_at?: string | null;
  created_at: string;
}

export interface MessageRead {
  seq: number;
  role: "user" | "assistant" | string;
  content: string;
  structured?: ChatResponse | null;
  outcome: string;
  created_at: string;
}

export interface ConversationDetail {
  conversation: { id: string; title: string; [k: string]: unknown };
  messages: MessageRead[];
  total_messages: number;
  limit: number;
  offset: number;
}

/* ---------- Action proposals (HITL) ---------- */
export type ProposalStatus =
  | "pending"
  | "approved"
  | "rejected"
  | "executed"
  | "failed"
  | "expired"
  | "cancelled";

export type RiskLevel = "low" | "medium" | "high";

export interface ProposalListItem {
  id: string;
  title: string;
  action_type: string;
  risk_level: RiskLevel | string;
  status: ProposalStatus | string;
  rationale: string;
  created_by_agent: string;
  requires_approval: boolean;
  related_entity_type?: string | null;
  related_entity_id?: string | null;
  requested_by?: string | null;
  created_at: string;
  expires_at: string;
  decided_at?: string | null;
}

export interface ProposalDetail extends ProposalListItem {
  business_id: string;
  conversation_id?: string | null;
  payload: Record<string, unknown>;
  payload_sha256: string;
  evidence?: unknown[] | null;
  verification?: {
    status: "verified" | "unverified";
    checks?: { name: string; passed: boolean; detail: string }[];
  } | null;
  decided_by?: string | null;
  decision_note?: string | null;
  executed_at?: string | null;
  execution_result?: {
    mode: "dry_run" | "live" | "email_recorded_not_sent" | "email_sent_smtp" | string;
    would_do?: string | null;
    executed?: boolean;
    outbox_id?: string | null;
    status?: string | null;
    sent_at?: string | null;
    details?: Record<string, unknown>;
  } | null;
  error_message?: string | null;
  updated_at: string;
  timeline?: {
    id: string;
    actor_type: string;
    actor_id?: string | null;
    event_type: string;
    created_at: string;
  }[];
}

export interface ProposalSummary {
  total: number;
  by_status: Partial<Record<ProposalStatus, number>>;
  pending_by_risk: Partial<Record<RiskLevel, number>>;
}

/* ---------- Integrations ---------- */
export interface IntegrationStatus {
  provider: string;
  status: string;
  last_synced_at?: string | null;
  last_batch_id?: string | null;
  account_count?: number;
  last_error_code?: string | null;
}

export interface SyncResult {
  batch_id?: string | null;
  provider: string;
  status: string;
  totals: { fetched: number; inserted: number; duplicates: number; errors: number };
  warnings?: string[];
}
