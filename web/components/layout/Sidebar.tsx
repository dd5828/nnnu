"use client";

/** 侧边栏：学习主线（课程学习闭环）常驻 + 「实验室」扩展功能默认收起 + 语言/主题切换器。 */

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

export default function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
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

  const renderLink = (item: NavItem) => {
    const Icon = item.icon;
    const label = t(item.key);
    return (
      <Link
        key={item.href}
        href={item.href}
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
        className="flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm hover:bg-accent"
      >
        <Icon className="size-4" />
        {label}
      </Link>
    );
  };

  return (
    <aside className="flex w-60 shrink-0 flex-col border-r border-border bg-sidebar-bg text-sidebar-fg">
      <div className="flex items-center gap-2 px-4 py-4">
        <span className="text-lg font-semibold">{t("common.appName")}</span>
      </div>

      <nav className="no-scrollbar flex-1 overflow-y-auto px-2">
        <div className="px-2.5 pb-1 pt-1 text-[11px] font-medium tracking-wider text-muted">
          {t("nav.groupLearn")}
        </div>
        <div className="space-y-0.5">{CORE_ITEMS.map(renderLink)}</div>

        {/* 聊天会话列表：记忆下面、实验室上面；原聊天页单独的会话列已并入这里 */}
        <SessionList onNavigate={onNavigate} />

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
              {LAB_ITEMS.map(renderLink)}
            </div>
          )}
        </div>

        <div className="mt-3 border-t border-border/60 pt-1.5">{renderLink(SETTINGS_ITEM)}</div>
      </nav>

      {mounted && (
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
