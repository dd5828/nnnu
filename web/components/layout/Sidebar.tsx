"use client";

/** 侧边栏：学习主线（课程学习闭环）常驻 + 「实验室」扩展功能默认收起 + 语言/主题切换器。
 *  桌面端可折叠成图标栏（默认展开，折叠状态由 AppShell 持久化）；窄屏抽屉始终按展开态渲染。 */

import { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BookOpen,
  Bot,
  Brain,
  ChartColumn,
  ChevronDown,
  Database,
  FlaskConical,
  GraduationCap,
  Home,
  ListChecks,
  MessageSquare,
  NotebookPen,
  PanelLeftClose,
  PanelLeftOpen,
  PenLine,
  Settings,
  Sparkles,
  Telescope,
  type LucideIcon,
} from "lucide-react";
import SessionList from "@/components/chat/SessionList";
import { useI18n } from "@/hooks/useI18n";
import { useMounted } from "@/hooks/useMounted";
import { useTheme } from "@/hooks/useTheme";
import { useChatStore } from "@/hooks/useChat";
import { THEMES } from "@/lib/theme";

interface NavItem {
  href: string;
  key: string;
  icon: LucideIcon;
}

/** 学习主线（课程学习闭环）：资料 → 学 → 练 → 测 → 评。 */
const CORE_ITEMS: NavItem[] = [
  { href: "/", key: "nav.home", icon: Home },
  { href: "/knowledge", key: "nav.knowledge", icon: Database },
  { href: "/book", key: "nav.book", icon: BookOpen },
  { href: "/learning", key: "nav.learning", icon: GraduationCap },
  { href: "/analytics", key: "nav.analytics", icon: ChartColumn },
  { href: "/questions", key: "nav.questions", icon: ListChecks },
  { href: "/memory", key: "nav.memory", icon: Brain },
];

/** 实验室（扩展与实验性能力）：不删功能，默认收起，避免冲淡主线场景。 */
const LAB_ITEMS: NavItem[] = [
  { href: "/co-writer", key: "nav.coWriter", icon: PenLine },
  { href: "/notebooks", key: "nav.notebooks", icon: NotebookPen },
  { href: "/research", key: "nav.research", icon: Telescope },
  { href: "/skills", key: "nav.skills", icon: Sparkles },
  { href: "/partners", key: "nav.partners", icon: MessageSquare },
  { href: "/agents", key: "nav.agents", icon: Bot },
  { href: "/playground", key: "nav.playground", icon: FlaskConical },
];

const SETTINGS_ITEM: NavItem = { href: "/settings", key: "nav.settings", icon: Settings };

const THEME_LABEL_KEYS: Record<string, string> = {
  light: "common.themeLight",
  beige: "common.themeBeige",
  dark: "common.themeDark",
  glass: "common.themeGlass",
};

function inSection(pathname: string, items: NavItem[]): boolean {
  return items.some(
    (item) => pathname === item.href || (item.href !== "/" && pathname.startsWith(`${item.href}/`))
  );
}

interface SidebarProps {
  onNavigate?: () => void;
  /** 桌面端折叠成图标栏（窄屏抽屉由 AppShell 传 false，始终展开） */
  collapsed?: boolean;
  onToggleCollapse?: () => void;
}

export default function Sidebar({ onNavigate, collapsed = false, onToggleCollapse }: SidebarProps) {
  const { t, lang, switchLanguage } = useI18n();
  const { theme, switchTheme } = useTheme();
  const mounted = useMounted();
  const pathname = usePathname() ?? "";
  // 当前就在实验室某个页面时默认展开（直接打开/刷新也能看到自己在哪）
  const onLabPage = inSection(pathname, LAB_ITEMS);
  const [labOpen, setLabOpen] = useState(onLabPage);
  const [lastPath, setLastPath] = useState(pathname);
  // 站内导航进入实验室页面时自动展开（render 期间调整状态，避免 effect 里 setState）
  if (pathname !== lastPath) {
    setLastPath(pathname);
    if (onLabPage) {
      setLabOpen(true);
    }
  }

  const renderLink = (item: NavItem, iconOnly = collapsed) => {
    const Icon = item.icon;
    const label = t(item.key);
    return (
      <Link
        key={item.href}
        href={item.href}
        aria-label={iconOnly ? label : undefined}
        title={iconOnly ? label : undefined}
        onClick={(event) => {
          // 点名「首页」永远回到空态首页（会话列表里再点开某个会话）；
          // 已经停在 `/` 时路由不变，光靠 Link 不会重置视图
          if (item.href === "/") {
            const modifier = event.metaKey || event.ctrlKey || event.shiftKey || event.altKey;
            if (!modifier) {
              useChatStore.getState().goHome();
            }
          }
          onNavigate?.(); // 窄屏：点导航项即收起抽屉（桌面端本来就没开）
        }}
        className={`flex items-center rounded-md text-sm hover:bg-accent ${
          iconOnly ? "justify-center px-0 py-2.5" : "gap-2.5 px-2.5 py-2"
        }`}
      >
        <Icon className="size-4 shrink-0" />
        {!iconOnly && label}
      </Link>
    );
  };

  return (
    <aside
      data-testid="sidebar-body"
      data-collapsed={collapsed}
      className={`flex shrink-0 flex-col border-r border-border bg-sidebar-bg text-sidebar-fg transition-[width] duration-200 ${
        collapsed ? "w-14" : "w-60"
      }`}
    >
      <div
        className={`flex items-center pt-3 ${
          collapsed ? "justify-center px-2" : "justify-between pl-3 pr-2"
        }`}
      >
        {!collapsed && (
          <span className="text-[11px] font-medium tracking-wider text-muted">
            {t("nav.groupLearn")}
          </span>
        )}
        <button
          type="button"
          data-testid="sidebar-collapse-toggle"
          onClick={onToggleCollapse}
          aria-label={collapsed ? t("nav.expandSidebar") : t("nav.collapseSidebar")}
          title={collapsed ? t("nav.expandSidebar") : t("nav.collapseSidebar")}
          className="hidden rounded-md p-1.5 text-muted transition-colors hover:bg-accent hover:text-foreground md:inline-flex"
        >
          {collapsed ? <PanelLeftOpen className="size-4" /> : <PanelLeftClose className="size-4" />}
        </button>
      </div>

      <nav className="no-scrollbar flex-1 overflow-y-auto px-2 pt-2">
        <div className="space-y-0.5">{CORE_ITEMS.map((item) => renderLink(item))}</div>

        {/* 聊天会话列表：记忆下面、实验室上面；折叠成图标栏时只藏界面、组件照常挂着拉会话列表 */}
        <div className={collapsed ? "hidden" : undefined}>
          <SessionList onNavigate={onNavigate} />
        </div>

        {collapsed ? (
          <>
            <div className="my-2 border-t border-border/60" />
            <div className="space-y-0.5">{LAB_ITEMS.map((item) => renderLink(item))}</div>
          </>
        ) : (
          <div className="mt-3 border-t border-border/60 pt-2">
            <button
              type="button"
              data-testid="nav-lab-toggle"
              aria-expanded={labOpen}
              aria-controls="nav-lab-items"
              title={t("nav.groupLabHint")}
              onClick={() => setLabOpen((prev) => !prev)}
              className="flex w-full items-center gap-1.5 rounded-md px-2.5 py-1.5 text-left text-[11px] font-medium tracking-wider text-muted transition-colors hover:bg-accent hover:text-foreground"
            >
              {t("nav.groupLab")}
              <span className="rounded bg-accent/70 px-1.5 text-[10px] font-normal tracking-normal">
                {LAB_ITEMS.length}
              </span>
              <ChevronDown
                className={`ml-auto size-3.5 transition-transform ${labOpen ? "rotate-180" : ""}`}
              />
            </button>
            {labOpen && (
              <div id="nav-lab-items" className="mt-0.5 space-y-0.5">
                {LAB_ITEMS.map((item) => renderLink(item))}
              </div>
            )}
          </div>
        )}

        <div className="mt-3 border-t border-border/60 pt-1.5">{renderLink(SETTINGS_ITEM)}</div>
      </nav>

      {!collapsed && mounted && (
        <div className="space-y-3 border-t border-border px-3 py-3 text-xs">
          <div>
            <div className="mb-1 opacity-70">{t("common.language")}</div>
            <div className="flex gap-1">
              {(["zh", "en"] as const).map((code) => (
                <button
                  key={code}
                  type="button"
                  onClick={() => switchLanguage(code)}
                  className={`rounded px-2 py-1 ${
                    lang === code ? "bg-primary text-primary-foreground" : "hover:bg-accent"
                  }`}
                >
                  {code === "zh" ? "中文" : "EN"}
                </button>
              ))}
            </div>
          </div>
          <div>
            <div className="mb-1 opacity-70">{t("common.theme")}</div>
            <div className="flex flex-wrap gap-1">
              {THEMES.map((value) => (
                <button
                  key={value}
                  type="button"
                  onClick={() => switchTheme(value)}
                  className={`rounded px-2 py-1 ${
                    theme === value ? "bg-primary text-primary-foreground" : "hover:bg-accent"
                  }`}
                >
                  {t(THEME_LABEL_KEYS[value])}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}
