import {
  FileSearch,
  FileText,
  Library,
  LayoutDashboard,
  Network,
  PanelLeft,
  Table2,
  type LucideIcon,
} from "lucide-react";
import { getMenuIcon } from "@/lib/menu-icons";
import type { CurrentUserMenu } from "@/types";

export type NavItem = {
  navigationId: string;
  label: string;
  path: string;
  icon: LucideIcon;
  externalUrl?: string;
  activePaths?: string[];
  adminOnly?: boolean;
  children?: NavItem[];
};

export const defaultNavItems: NavItem[] = [
  {
    navigationId: "dashboard",
    label: "Dashboard",
    path: "/dashboard",
    icon: LayoutDashboard,
  },

  {
    navigationId: "examples",
    label: "页面示例",
    path: "/examples",
    icon: FileText,
    children: [
      {
        navigationId: "examples-basic-form",
        label: "表单示例",
        path: "/forms/basic",
        icon: FileText,
      },
      {
        navigationId: "examples-list",
        label: "列表页 Demo",
        path: "/examples/list",
        icon: Table2,
      },
      {
        navigationId: "examples-tree",
        label: "树形结构 Demo",
        path: "/examples/tree",
        icon: Network,
      },
      {
        navigationId: "examples-tree-table",
        label: "左树右表 Demo",
        path: "/examples/tree-table",
        icon: PanelLeft,
      },
      {
        navigationId: "examples-detail",
        label: "详情页 Demo",
        path: "/examples/detail",
        icon: FileSearch,
      },
    ],
  },
];

const adminNavItems: NavItem[] = [
  {
    navigationId: "knowledge-management",
    label: "知识管理",
    path: "/knowledge-bases",
    icon: Library,
    adminOnly: true,
    children: [
      {
        navigationId: "knowledge-bases",
        label: "知识库",
        path: "/knowledge-bases",
        icon: Library,
        adminOnly: true,
      },
      {
        navigationId: "knowledge-base-trial",
        label: "知识库试问",
        path: "/knowledge-bases/trial",
        icon: FileSearch,
        adminOnly: true,
      },
    ],
  },
];

const adminOnlyPaths = ["/knowledge-bases"];

function isAdminOnlyPath(path: string) {
  return adminOnlyPaths.some(
    (adminOnlyPath) =>
      path === adminOnlyPath || path.startsWith(`${adminOnlyPath}/`),
  );
}

export function getStaticNavItems(isAdmin: boolean): NavItem[] {
  if (!isAdmin) return defaultNavItems;

  return [defaultNavItems[0], ...adminNavItems, ...defaultNavItems.slice(1)];
}

function collectNavPaths(items: NavItem[]) {
  const paths = new Set<string>();

  const walk = (navItems: NavItem[]) => {
    navItems.forEach((item) => {
      paths.add(item.path);
      if (item.externalUrl) paths.add(item.externalUrl);
      if (item.children?.length) walk(item.children);
    });
  };

  walk(items);
  return paths;
}

function filterDuplicateNavItems(
  items: NavItem[],
  existingPaths: Set<string>,
): NavItem[] {
  const nextItems: NavItem[] = [];

  items.forEach((item) => {
    const key = item.externalUrl ?? item.path;
    if (existingPaths.has(key)) return;

    existingPaths.add(key);

    const children = item.children?.length
      ? filterDuplicateNavItems(item.children, existingPaths)
      : undefined;

    if (item.children?.length && !children?.length) return;

    nextItems.push({
      ...item,
      children: children?.length ? children : undefined,
    });
  });

  return nextItems;
}

function toNavItem(menu: CurrentUserMenu): NavItem | null {
  if (menu.visible !== 1) return null;

  const sortedChildren = [...(menu.children ?? [])].sort(
    (a, b) => a.sortOrder - b.sortOrder,
  );
  const children = sortedChildren
    .map((child) => toNavItem(child))
    .filter((item): item is NavItem => Boolean(item));

  if (menu.menuType === "DIR" && children.length === 0) return null;

  if (menu.menuType === "LINK" && !menu.externalUrl) return null;

  const externalUrl = menu.menuType === "LINK" ? menu.externalUrl : "";
  const path = externalUrl || menu.path;

  if (!path) return null;

  return {
    navigationId: `menu:${menu.id}`,
    label: menu.menuName,
    path,
    icon: getMenuIcon(menu.icon),
    externalUrl: externalUrl || undefined,
    adminOnly: isAdminOnlyPath(path),
    children: children.length > 0 ? children : undefined,
  };
}

export function convertUserMenusToNavItems(menus: CurrentUserMenu[]): NavItem[] {
  return [...menus]
    .sort((a, b) => a.sortOrder - b.sortOrder)
    .map((menu) => toNavItem(menu))
    .filter((item): item is NavItem => Boolean(item));
}

export function filterNavItemsByAccess(
  items: NavItem[],
  isAdmin: boolean,
): NavItem[] {
  return items.reduce<NavItem[]>((result, item) => {
    if (item.adminOnly && !isAdmin) return result;

    const children = item.children?.length
      ? filterNavItemsByAccess(item.children, isAdmin)
      : undefined;

    if (item.children?.length && !children?.length) return result;

    result.push({
      ...item,
      children: children?.length ? children : undefined,
    });
    return result;
  }, []);
}

export function mergeNavItems(
  baseItems: NavItem[],
  userItems: NavItem[],
): NavItem[] {
  const existingPaths = collectNavPaths(baseItems);
  const dedupedUserItems = filterDuplicateNavItems(userItems, existingPaths);

  return [...baseItems, ...dedupedUserItems];
}

export function createUserMenuTitleMap(
  menus: CurrentUserMenu[],
): Record<string, string> {
  const titleMap: Record<string, string> = {};

  const walk = (items: CurrentUserMenu[]) => {
    items.forEach((item) => {
      if (item.visible !== 1) return;

      const path = item.menuType === "LINK" ? item.externalUrl : item.path;
      if (path) titleMap[path] = item.menuName;
      if (item.children?.length) walk(item.children);
    });
  };

  walk(menus);
  return titleMap;
}

export const staticRouteTitleMap: Record<string, string> = {
  "/dashboard": "Dashboard",
  "/knowledge-bases": "知识库",
  "/knowledge-bases/trial": "联合知识库试问",
  "/forms/basic": "表单示例",
  "/examples": "页面示例",
  "/examples/list": "列表页 Demo",
  "/examples/tree": "树形结构 Demo",
  "/examples/tree-table": "左树右表 Demo",
  "/examples/detail": "详情页 Demo",
  "/settings": "系统设置",
  "/system": "系统管理",
  "/system/user": "用户管理",
  "/system/dept": "部门管理",
  "/system/dict": "字典管理",
  "/system/config": "配置管理",
  "/system/role": "角色管理",
  "/system/menu": "菜单管理",
  "/system/login-log": "登录日志",
  "/system/oper-log": "操作日志",
  "/system/file": "文件管理",
  "/account/profile": "个人中心",
  "/account/change-password": "修改密码",
};

export const navItems = defaultNavItems;
export const routeTitleMap = staticRouteTitleMap;
