import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { AppSidebar } from "@/components/layout/app-sidebar";
import { useAuthStore } from "@/store/auth-store";

const adminUser = {
  id: 1,
  username: "admin",
  nickname: "管理员",
  roles: [{ id: 1, roleName: "超级管理员", roleCode: "ADMIN" }],
};

const regularUser = {
  ...adminUser,
  roles: [{ id: 2, roleName: "普通用户", roleCode: "USER" }],
};

function setSidebarUser(user: typeof adminUser) {
  useAuthStore.setState({
    user,
    token: "test-token",
    isAuthenticated: true,
    isLoadingUser: false,
    menus: [],
    isLoadingMenus: true,
  });
}

describe("知识管理导航", () => {
  beforeEach(() => {
    setSidebarUser(adminUser);
  });

  it("仅为 ADMIN 呈现知识库入口", async () => {
    render(
      <MemoryRouter>
        <AppSidebar collapsed={false} />
      </MemoryRouter>,
    );

    expect(screen.getByRole("link", { name: "知识管理" })).toHaveAttribute(
      "href",
      "/knowledge-bases",
    );

    setSidebarUser(regularUser);
    await waitFor(() => {
      expect(
        screen.queryByRole("link", { name: "知识管理" }),
      ).not.toBeInTheDocument();
    });
  });
});
