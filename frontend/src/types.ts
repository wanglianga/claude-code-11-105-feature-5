export type Role = "shareholder" | "proxy" | "secretary" | "auditor" | "handler";

export interface Person {
  id: number;
  code: string;
  name: string;
  role: Role;
}

export interface RegisterEntry {
  person: Person;
  share_class: string;
  shares: number;
}

export interface Proposal {
  id: number;
  code: string;
  title: string;
  detail: string;
  eligible_classes: string;
  pass_rule: string;
  deadline: string;
  status: "open" | "sealed";
  sealed_at?: string | null;
}

export interface Recusal {
  id: number;
  person_id: number;
  person_code: string;
  person_name: string;
  shares: number;
  reason: string;
  version: number;
  effective_at: string;
}

export interface Delegation {
  id: number;
  proposal_id: number;
  shareholder: Person;
  proxy: Person;
  shares: number;
  status: "pending" | "confirmed" | "revoked";
  confirmed_at?: string | null;
  revoked_at?: string | null;
  created_at: string;
}

export interface Credential {
  id: number;
  token: string;
  proposal_id: number;
  shareholder_id: number;
  holder_id: number;
  holder_name: string;
  shares: number;
  status: "issued" | "voided";
  voided_at?: string | null;
  void_reason?: string | null;
  created_at: string;
}

export type Choice = "for" | "against" | "abstain";

export interface Ballot {
  id: number;
  proposal_id: number;
  shareholder_id: number;
  voter_id: number;
  credential_id?: number | null;
  delegation_id?: number | null;
  mode: "credential" | "online";
  choice: Choice;
  shares: number;
  status: "active" | "withdrawn" | "late_rejected";
  rejected_reason?: string | null;
  submitted_at: string;
  resolved_at?: string | null;
}

export interface TallySnapshot {
  proposal_id: number;
  version: number;
  trigger: string;
  status: "open" | "sealed";
  eligible_total: number;
  recused_shares: number;
  absent_shares: number;
  attending_base: number;
  active_shares: number;
  for_shares: number;
  against_shares: number;
  abstain_shares: number;
  participating_shares: number;
  passed: boolean | null;
  rule: string;
  generated_at: string;
}

export interface TallyVersion {
  id: number;
  version: number;
  trigger: string;
  snapshot: TallySnapshot;
  created_at: string;
}

export interface ShareView {
  proposal_id: number;
  shareholder_id: number;
  register_shares: number;
  recused_shares: number;
  attending: boolean;
  delegated_confirmed: number;
  self_available: number;
  proxy_available_breakdown: Array<{
    proxy_id: number;
    proxy_code: string;
    proxy_name: string;
    delegated_shares: number;
    used_shares: number;
    available: number;
  }>;
  self_used: number;
  proxy_used_breakdown: Array<{ proxy_code: string; used_shares: number }>;
}

export interface Note {
  id: number;
  proposal_id?: number | null;
  recipient_id?: number | null;
  title: string;
  body: string;
  created_at: string;
}

export interface Denial {
  id: number;
  proposal_id?: number | null;
  actor_id?: number | null;
  endpoint: string;
  payload_json: string;
  reason_code: string;
  reason_detail: string;
  created_at: string;
}

export interface ReviewCase {
  id: number;
  proposal_id: number;
  requester_id: number;
  title: string;
  detail: string;
  status: "open" | "resolved";
  resolution?: string | null;
  created_at: string;
  resolved_at?: string | null;
}

export interface LedgerRow {
  voter_id: number;
  voter_code: string;
  voter_name: string;
  shareholder_id: number;
  shareholder_code: string;
  used_shares: number;
}

// ---------- 增发认购（虚构） ----------
export type PlanMode = "prepay" | "pay_after";

export interface PlanTotals {
  total_shares: number;
  pending_payment: number;
  confirmed: number;
  registered: number;
  reclaimed: number;
  cancelled: number;
  remaining: number;
}

export interface SubscriptionPlan {
  id: number;
  code: string;
  title: string;
  detail: string;
  mode: PlanMode;
  total_shares: number;
  price_per_share: number;
  status: "open" | "withdrawn" | "closed";
  approved_ref: string;
  pay_window_seconds: number;
  registration_expected_by?: string | null;
  created_at: string;
  withdrawn_at?: string | null;
  withdraw_reason?: string | null;
  totals: PlanTotals;
}

export interface SubscriptionRound {
  id: number;
  plan_id: number;
  round_no: number;
  status: "collecting" | "allocated" | "closed";
  available_shares: number;
  rule_text: string;
  pay_deadline?: string | null;
  created_at: string;
  allocated_at?: string | null;
}

export interface FundsOverview {
  plan_id: number;
  plan_code: string;
  currency: string;
  verified_collections: number;
  reported_collections: number;
  voided_collections: number;
  confirmed_net: number;
  refunds_total: number;
  refunds_by_status: Record<string, number>;
  escrow_pending: number;
  conservation_lhs: number;
  conservation_rhs: number;
  balanced: boolean;
  note: string;
}

export interface PlanDetail {
  plan: SubscriptionPlan;
  rounds: SubscriptionRound[];
  funds: FundsOverview;
}

export interface RosterEntry {
  person_id: number;
  code: string;
  name: string;
  note: string;
}

export interface AllocationTraceRow {
  application_id: number;
  person_id: number;
  requested: number;
  exact: string;
  base: number;
  remainder: string;
  remainder_boost?: boolean;
  allocated: number;
}

export interface BoardRound extends SubscriptionRound {
  allocation_trace?: { rule: string; available_shares: number; applications: AllocationTraceRow[] } | null;
}

export interface BoardApplication {
  id: number;
  round_no: number;
  shareholder: string;
  requested_shares: number;
  declared_cap: number;
  status: string;
  created_at: string;
}

export interface BoardAllocation {
  id: number;
  round_no: number;
  shareholder: string;
  shares: number;
  amount_due: number;
  paid_verified: number;
  status: string;
  created_at: string;
}

export interface BoardCollection {
  id: number;
  shareholder: string;
  purpose: "prepay" | "payment";
  amount: number;
  status: string;
  reference: string;
  application_id?: number | null;
  allocation_id?: number | null;
  note: string;
  created_at: string;
}

export interface BoardRefund {
  id: number;
  shareholder: string;
  amount: number;
  reason: string;
  status: string;
  reference?: string | null;
  note: string;
  created_at: string;
}

export interface BoardReceipt {
  id: number;
  allocation_id: number;
  receipt_no: string;
  shares: number;
  late: boolean;
  note: string;
  received_at: string;
}

export interface BoardHolding {
  id: number;
  shareholder: string;
  shares: number;
  allocation_id: number;
  receipt_id: number;
  registered_at: string;
}

export interface BoardData {
  rounds: BoardRound[];
  applications: BoardApplication[];
  allocations: BoardAllocation[];
  collections: BoardCollection[];
  refunds: BoardRefund[];
  receipts: BoardReceipt[];
  holdings: BoardHolding[];
}

export interface MyApplication {
  id: number;
  plan_id: number;
  plan_code: string;
  round_no: number;
  requested_shares: number;
  declared_cap: number;
  status: string;
  next_step: string;
  created_at: string;
}

export interface MyAllocation {
  id: number;
  plan_id: number;
  plan_code: string;
  round_no: number;
  shares: number;
  amount_due: number;
  paid_verified: number;
  status: string;
  pay_deadline?: string | null;
  next_step: string;
  created_at: string;
}

export interface MyCollection {
  id: number;
  plan_code: string;
  purpose: "prepay" | "payment";
  amount: number;
  status: string;
  reference: string;
  note: string;
  created_at: string;
}

export interface MyRefund {
  id: number;
  plan_code: string;
  amount: number;
  reason: string;
  status: string;
  reference?: string | null;
  note: string;
  next_step: string;
  created_at: string;
}

export interface MyHolding {
  id: number;
  plan_code: string;
  shares: number;
  receipt_no: string;
  late: boolean;
  registered_at: string;
}

export interface MySubscriptions {
  applications: MyApplication[];
  allocations: MyAllocation[];
  collections: MyCollection[];
  refunds: MyRefund[];
  holdings: MyHolding[];
}
