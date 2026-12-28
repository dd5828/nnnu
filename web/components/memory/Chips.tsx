"use client";

/** 记忆工作台的选中项芯片行（L3 文档 / L2·L1 分面 / 文件，共用一套外观）。 */

export interface ChipItem {
  value: string;
  label: string;
  count?: number;
}

interface Props {
  items: ChipItem[];
  active: string | null;
  onSelect: (value: string) => void;
  testId?: string;
}

export default function ChipRow({ items, active, onSelect, testId }: Props) {
  return (
    <div data-testid={testId} className="flex flex-wrap gap-2">
      {items.map((item) => {
        const isActive = item.value === active;
        return (
          <button
            key={item.value}
            type="button"
            data-value={item.value}
            aria-pressed={isActive}
            onClick={() => onSelect(item.value)}
            className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs transition-colors ${
              isActive
                ? "border-primary/30 bg-primary/10 font-medium text-primary"
                : "border-border/70 bg-background/50 text-muted hover:bg-accent hover:text-foreground"
            }`}
          >
            {item.label}
            {item.count !== undefined && (
              <span
                className={`rounded-full px-1.5 text-[10px] tabular-nums ${
                  isActive ? "bg-primary/15" : "bg-accent/70"
                }`}
              >
                {item.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
