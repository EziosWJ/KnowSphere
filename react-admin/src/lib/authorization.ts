import type { CurrentUser } from "@/types";

/**
 * The browser only uses this role check to shape the experience. Protected
 * knowledge-management requests remain authorized by the Go API.
 */
export function isAdminUser(user: Pick<CurrentUser, "roles"> | null | undefined) {
  return user?.roles.some((role) => role.roleCode === "ADMIN") ?? false;
}
