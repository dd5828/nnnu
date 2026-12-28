"use client";

/** 首页起步建议（§7.21）：输入框下面的三条「接下来值得探索什么」。
 *
 * 每一行展示后端生成的 `label`，点击后把 `prompt` 当作本人的消息走正常发送链路。
 * 生成、缓存、何时重生成都在后端（`services/suggestions.py`）；这里只负责展示、
 * 遇到 stale 时等后台生成完再读一次，以及手动「换一批」。
 * 没有通用兜底文案：这些行的价值在于贴合本人的学习痕迹，空白时只留一个重生成按钮。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Loader2, Sparkles } from "lucide-react";
import { useI18n } from "@/hooks/useI18n";
import { apiFetch } from "@/lib/api";

interface Suggestion {
  label: string;
  prompt: string;
}

interface SuggestionPayload {
  suggestions: Suggestion[];
  /** 后端正在后台重生成这组建议时为 true。 */
  stale: boolean;
}

// 后台重生成是一次模型调用，冷启动时比一个轮询间隔长：几次间隔重读既能等到结果，
// 又没变成轮询；拿到就停，超过次数交给手动按钮。
const RESETTLE_MS = 3500;
const RESETTLE_ATTEMPTS = 4;

type View =
  | { kind: "loading" }
  | { kind: "ready"; items: Suggestion[] }
  | { kind: "working" }
  | { kind: "idle"; note?: "no-material" };

export default function StarterSuggestions({
  onPick,
  disabled = false,
}: {
  /** 点击一行：把它的 prompt 当作用户消息发出去。 */
  onPick: (prompt: string) => void;
  disabled?: boolean;
}) {
  const { t } = useI18n();
  // 生成好的 label 已经是学习者的输出语言，不再过 i18n 表：万一它恰好等于某个键名，
  // 会被替换成无关的翻译。这里只翻译组件自己的按钮文案。
  const [view, setView] = useState<View>({ kind: "loading" });
  const [picked, setPicked] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const load = useCallback(async (signal?: AbortSignal): Promise<SuggestionPayload | null> => {
    try {
      return await apiFetch<SuggestionPayload>("/api/v1/dashboard/suggestions", {
        signal,
        cache: "no-store",
      });
    } catch {
      return null;
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      const payload = await load(controller.signal);
      if (controller.signal.aborted) {
        return;
      }
      if (payload?.suggestions.length) {
        setView({ kind: "ready", items: payload.suggestions });
        return;
      }
      // 还没有结果：后端说正在生成就等它并显示进行中，否则交给手动按钮。
      if (!payload?.stale) {
        setView({ kind: "idle", note: payload ? "no-material" : undefined });
        return;
      }
      setView({ kind: "working" });
      let attempt = 0;
      const collect = () => {
        void load(controller.signal).then((next) => {
          if (controller.signal.aborted) {
            return;
          }
          if (next?.suggestions.length) {
            setView({ kind: "ready", items: next.suggestions });
            return;
          }
          if (++attempt < RESETTLE_ATTEMPTS) {
            timerRef.current = setTimeout(collect, RESETTLE_MS);
            return;
          }
          setView({ kind: "idle" });
        });
      };
      timerRef.current = setTimeout(collect, RESETTLE_MS);
    })();
    return () => {
      controller.abort();
      if (timerRef.current) {
        clearTimeout(timerRef.current);
      }
    };
  }, [load]);

  const generate = useCallback(async () => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
    }
    setView({ kind: "working" });
    try {
      const payload = await apiFetch<SuggestionPayload>("/api/v1/dashboard/suggestions/refresh", {
        method: "POST",
      });
      if (payload.suggestions.length) {
        setView({ kind: "ready", items: payload.suggestions });
        return;
      }
      // 空结果可能是这次没生成出来（旧推荐还在缓存里），不能据此显示「历史还不够」
      setView((prev) => (prev.kind === "ready" ? prev : { kind: "idle" }));
    } catch {
      // 生成失败不弹错误条：按钮留着，用户还可以再点。
      setView((prev) => (prev.kind === "ready" ? prev : { kind: "idle" }));
    }
  }, []);

  const pick = useCallback(
    (prompt: string) => {
      if (picked) {
        return;
      }
      setPicked(true);
      onPick(prompt);
    },
    [onPick, picked]
  );

  // 第一次读还没回来时什么都不渲染：晚一拍出现比闪烁一下更安静。
  if (view.kind === "loading") {
    return null;
  }

  return (
    // max-w-3xl + px-4 与 Composer 的内层容器对齐，三行字从输入框左缘起头。
    <div className="group/starters mx-auto w-full max-w-3xl px-4 pb-3">
      {view.kind === "ready" && (
        <ul className="flex flex-col items-start">
          {view.items.map((item) => (
            <li key={item.label} className="max-w-full">
              <button
                type="button"
                disabled={disabled || picked}
                onClick={() => pick(item.prompt)}
                title={item.prompt}
                className="group/line flex max-w-full items-baseline gap-1.5 py-[5px] text-left text-[15px] leading-snug text-foreground/75 transition-colors duration-200 hover:text-primary focus-visible:text-primary focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-40"
              >
                <span className="truncate">{item.label}</span>
                {/* 箭头是邀请：静止时就带主题色，悬停右移一点 */}
                <span
                  aria-hidden="true"
                  className="shrink-0 text-primary/70 transition-all duration-200 ease-out group-hover/line:translate-x-1 group-hover/line:text-primary group-focus-visible/line:translate-x-1"
                >
                  →
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="flex items-center gap-2.5 pt-1.5">
        <button
          type="button"
          data-testid="starters-refresh"
          onClick={() => void generate()}
          disabled={view.kind === "working" || disabled}
          className={`inline-flex items-center gap-1.5 text-xs transition-all duration-200 hover:text-foreground disabled:cursor-default ${
            // 有推荐时这是安静的小按钮，悬停才浮现；没有内容时它是唯一出路，常驻。
            view.kind === "ready"
              ? "text-muted opacity-0 focus-visible:opacity-100 group-hover/starters:opacity-100"
              : "text-muted"
          }`}
        >
          {view.kind === "working" ? (
            <Loader2 className="h-3 w-3 animate-spin" />
          ) : (
            <Sparkles className="h-3 w-3" />
          )}
          {view.kind === "working"
            ? t("chat.starterFinding")
            : view.kind === "ready"
              ? t("chat.starterReroll")
              : t("chat.starterSuggest")}
        </button>

        {view.kind === "idle" && view.note === "no-material" && (
          <span className="text-xs text-muted">{t("chat.starterNoMaterial")}</span>
        )}
      </div>
    </div>
  );
}
