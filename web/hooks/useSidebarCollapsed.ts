"use client";

/** 侧栏折叠状态：Zustand + localStorage 记忆（默认展开）。
 *  服务端渲染按展开态，挂载后再水合存储值，避免 hydration 不一致。 */

import { useCallback, useEffect } from "react";
import { create } from "zustand";

export const SIDEBAR_COLLAPSED_KEY = "nnnu-sidebar-collapsed";

interface SidebarState {
  collapsed: boolean;
  setCollapsed: (collapsed: boolean) => void;
  hydrateFromStorage: () => void;
}

const useSidebarStore = create<SidebarState>()((set) => ({
  collapsed: false,
  setCollapsed: (collapsed) => {
    set({ collapsed });
    try {
      localStorage.setItem(SIDEBAR_COLLAPSED_KEY, collapsed ? "1" : "0");
    } catch {
      // 存储不可用（隐私模式等）：只影响刷新后的记忆
    }
  },
  hydrateFromStorage: () => {
    try {
      if (localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === "1") {
        set({ collapsed: true });
      }
    } catch {
      // 存储不可用：保持默认展开
    }
  },
}));

export function useSidebarCollapsed() {
  const collapsed = useSidebarStore((s) => s.collapsed);
  const setCollapsed = useSidebarStore((s) => s.setCollapsed);
  const hydrateFromStorage = useSidebarStore((s) => s.hydrateFromStorage);

  useEffect(() => {
    hydrateFromStorage();
  }, [hydrateFromStorage]);

  const toggle = useCallback(() => setCollapsed(!collapsed), [collapsed, setCollapsed]);

  return { collapsed, toggle };
}
