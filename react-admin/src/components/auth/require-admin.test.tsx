import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { RequireAdmin } from "@/components/auth/require-admin";
import { useAuthStore } from "@/store/auth-store";

const user = {
  id: 1,
  username: "admin",
  nickname: "管理员",
  roles: [{ id: 1, roleName: "超级管理员", roleCode: "ADMIN" }],
};

function renderProtectedPage(roleCode: string) {
  useAuthStore.setState({
    user: { ...user, roles: [{ ...user.roles[0], roleCode }] },
    token: "test-token",
    isAuthenticated: true,
    isLoadingUser: false,
  });

  return render(
    <MemoryRouter initialEntries={["/knowledge-bases"]}>
      <Routes>
        <Route
          path="/knowledge-bases"
          element={
            <RequireAdmin>
              <div>知识库内容</div>
            </RequireAdmin>
          }
        />
        <Route path="/dashboard" element={<div>Dashboard</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("RequireAdmin", () => {
  it("允许 ADMIN 访问知识管理页面", () => {
    renderProtectedPage("ADMIN");

    expect(screen.getByText("知识库内容")).toBeInTheDocument();
  });

  it("拦截非 ADMIN 并回到 Dashboard", () => {
    renderProtectedPage("USER");

    expect(screen.queryByText("知识库内容")).not.toBeInTheDocument();
    expect(screen.getByText("Dashboard")).toBeInTheDocument();
  });
});
