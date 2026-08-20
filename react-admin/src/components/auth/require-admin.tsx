import type { PropsWithChildren } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { isAdminUser } from "@/lib/authorization";
import { useAuthStore } from "@/store/auth-store";

/**
 * This client-side guard keeps the protected area out of ordinary navigation.
 * The Go API remains the authority for every knowledge-management request.
 */
export function RequireAdmin({ children }: PropsWithChildren) {
  const location = useLocation();
  const user = useAuthStore((state) => state.user);

  if (!user) return null;

  if (!isAdminUser(user)) {
    return <Navigate to="/dashboard" replace state={{ from: location }} />;
  }

  return children;
}
