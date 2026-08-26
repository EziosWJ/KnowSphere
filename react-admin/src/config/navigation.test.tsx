import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AppSidebar } from "@/components/layout/app-sidebar";
import { getStaticNavItems } from "@/config/navigation";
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

  it("使用稳定身份呈现知识管理分组及两个入口", () => {
    const knowledgeManagement = getStaticNavItems(true).find(
      (item) => item.navigationId === "knowledge-management",
    );

    expect(knowledgeManagement).toMatchObject({
      label: "知识管理",
      path: "/knowledge-bases",
    });
    expect(
      knowledgeManagement?.children?.map(({ navigationId, label, path }) => ({
        navigationId,
        label,
        path,
      })),
    ).toEqual([
      {
        navigationId: "knowledge-bases",
        label: "知识库",
        path: "/knowledge-bases",
      },
      {
        navigationId: "knowledge-base-trial",
        label: "知识库试问",
        path: "/knowledge-bases/trial",
      },
    ]);
  });

  it("仅为 ADMIN 呈现知识管理分组及入口", async () => {
    render(
      <MemoryRouter>
        <AppSidebar collapsed={false} />
      </MemoryRouter>,
    );

    const group = screen.getByRole("button", { name: "知识管理" });
    expect(group).toBeInTheDocument();

    fireEvent.click(group);
    expect(screen.getByRole("link", { name: "知识库" })).toHaveAttribute(
      "href",
      "/knowledge-bases",
    );
    expect(
      screen.getByRole("link", { name: "知识库试问" }),
    ).toHaveAttribute("href", "/knowledge-bases/trial");

    setSidebarUser(regularUser);
    await waitFor(() => {
      expect(
        screen.queryByRole("button", { name: "知识管理" }),
      ).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "知识库" })).not.toBeInTheDocument();
      expect(
        screen.queryByRole("link", { name: "知识库试问" }),
      ).not.toBeInTheDocument();
    });
  });

  it.each([
    ["/knowledge-bases", "知识库"],
    ["/knowledge-bases/trial", "知识库试问"],
  ])("路径 %s 只高亮叶子菜单 %s，目录不高亮", async (pathname, activeLabel) => {
    render(
      <MemoryRouter initialEntries={[pathname]}>
        <AppSidebar collapsed={false} />
      </MemoryRouter>,
    );

    const group = screen.getByRole("button", { name: "知识管理" });
    await waitFor(() => expect(group).toHaveAttribute("aria-expanded", "true"));

    const knowledgeBaseLink = screen.getByRole("link", { name: "知识库" });
    const trialLink = screen.getByRole("link", { name: "知识库试问" });
    const activeLink = activeLabel === "知识库" ? knowledgeBaseLink : trialLink;
    const inactiveLink = activeLabel === "知识库" ? trialLink : knowledgeBaseLink;

    expect(activeLink).toHaveClass("bg-blue-50");
    expect(inactiveLink).not.toHaveClass("bg-blue-50");
    expect(group).not.toHaveClass("bg-blue-50");
  });
});
