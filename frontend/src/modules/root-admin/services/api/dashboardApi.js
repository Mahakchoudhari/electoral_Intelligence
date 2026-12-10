import { rootAdminRequest } from "./http.js";

export async function fetchDashboardSummary() {
  return rootAdminRequest("/api/root-admin/dashboard/summary");
}
