export type ChartType = "kpi" | "bar" | "line" | "area" | "pie" | "scatter" | "table";
export type NumberFormat = "number" | "integer" | "decimal" | "percent" | "currency" | "compact";
export type Role = "sales_manager" | "operations_manager" | "hr_manager" | "security_admin" | "tenant_admin";

export type User = { email: string; role: Role; tenant_id: string };
export type AuthResponse = { access_token: string; user: User };
export type TenantUser = { email: string; display_name: string; status: string; role_name: string };
export type InvitePayload = { email: string; display_name: string; role: Role; password: string };

export type Widget = {
  id: string;
  title: string;
  description: string;
  chart_type: ChartType;
  data: Record<string, unknown>[];
  sql?: string | null;
  x_field?: string | null;
  y_fields: string[];
  series_field?: string | null;
  value_field?: string | null;
  number_format: NumberFormat;
  layout: {
    col_span: number;
    row_span: number;
  };
};

export type MetaResponse = {
  app_name: string;
  model: string;
  copilot_mode: "openai";
  llm_configured: boolean;
  self_registration_enabled: boolean;
};

export type ManagedDataSource = {
  name: string;
  status: "connected";
  engine: string;
  database: string;
  host: string;
  tenant_binding: string;
  credential_policy: string;
  enabled_domains: string[];
};

export type SecureDashboardResponse = {
  title: string;
  message: string;
  mode: "openai";
  widgets: Widget[];
  security: { tenant_id: string; role: Role; prompt_decision: string };
};

export const ADMIN_ROLES: Role[] = ["tenant_admin", "security_admin"];

/** Roles each administrator may assign; mirrors ASSIGNABLE_ROLES in the API. */
export const ASSIGNABLE_ROLES: Partial<Record<Role, Role[]>> = {
  tenant_admin: ["sales_manager", "operations_manager", "hr_manager", "security_admin", "tenant_admin"],
  security_admin: ["sales_manager", "operations_manager", "security_admin"],
};

export const ROLE_LABELS: Record<Role, string> = {
  sales_manager: "Sales manager",
  operations_manager: "Operations manager",
  hr_manager: "HR manager",
  security_admin: "Security administrator",
  tenant_admin: "Tenant administrator",
};

export function isAdmin(role: Role | undefined): boolean {
  return role !== undefined && ADMIN_ROLES.includes(role);
}
