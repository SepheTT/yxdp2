import { Button } from "@/components/ui/button";

export function moveOrderedItem<T>(items: T[], from: number, to: number): T[] {
  if (to < 0 || to >= items.length) return items;
  const updated = [...items];
  [updated[from], updated[to]] = [updated[to], updated[from]];
  return updated;
}

export function OrderedItemActions({ label, disabled, first, last, upText = "上移", expanded, onMoveUp, onMoveDown,
  onToggle, onRemove }: {
  label?: string; disabled: boolean; first: boolean; last?: boolean; upText?: string; expanded?: boolean;
  onMoveUp: () => void; onMoveDown?: () => void; onToggle?: () => void; onRemove: () => void;
}) {
  const name = (action: string) => label ? `${action} ${label}` : undefined;
  return <>
    <Button type="button" variant="ghost" size="sm" disabled={disabled || first} aria-label={name(upText)}
      onClick={onMoveUp}>{upText}</Button>
    {onMoveDown && <Button type="button" variant="ghost" size="sm" disabled={disabled || last} aria-label={name("下移")}
      onClick={onMoveDown}>下移</Button>}
    {onToggle && <Button type="button" variant="ghost" size="sm" disabled={disabled} aria-expanded={expanded}
      aria-label={name("设置")} onClick={onToggle}>设置</Button>}
    <Button type="button" variant="ghost" size="sm" disabled={disabled} aria-label={name("移除")}
      onClick={onRemove}>移除</Button>
  </>;
}
