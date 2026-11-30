import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import {
  ChevronRight,
  Folder,
  FolderOpen,
  Pencil,
  Plus,
  Trash2,
  Tag,
} from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { useMedcaseCategories } from "@/hooks/useMedcaseCategories";
import {
  createMedcaseCategory,
  renameMedcaseCategory,
  deleteMedcaseCategory,
  MEDCASE_DND_MIME,
  type MedcaseCategory,
} from "@/lib/medcase-categories";

type Props = {
  categories: MedcaseCategory[];
  loading?: boolean;
  error?: string;
  reload: () => Promise<void>;
  selected?: string;
  onSelect?: (id: string) => void;
  values?: string[];
  onChange?: (ids: string[]) => void;
  singleSelection?: {
    value?: string;
    excludedId: string;
    onChange: (id: string) => void;
  };
  onDrop?: (medcaseId: string, categoryId: string) => Promise<void>;
  disabled?: boolean;
  onMutated?: () => void;
};

export function MedcaseCategoryTree({
  categories,
  loading,
  error,
  reload,
  selected = "all",
  onSelect,
  values = [],
  onChange,
  singleSelection,
  onDrop,
  disabled,
  onMutated,
}: Props) {
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const radioGroupName = useId();
  const [rootOpen, setRootOpen] = useState(true);
  const [active, setActive] = useState(selected);
  const mutationLock = useRef(false);
  const editorCancelled = useRef(false);
  useEffect(() => setActive(selected), [selected]);
  const [editor, setEditor] = useState<{
    id?: string;
    parent: string | null;
    name: string;
  } | null>(null);
  const [deleting, setDeleting] = useState<MedcaseCategory | null>(null);
  const [busy, setBusy] = useState(false);
  const [dragTarget, setDragTarget] = useState("");
  const children = useMemo(() => {
    const map = new Map<string | null, MedcaseCategory[]>();
    for (const category of categories) {
      const siblings = map.get(category.parent_id) || [];
      siblings.push(category);
      map.set(category.parent_id, siblings);
    }
    return map;
  }, [categories]);
  const mutate = async (action: () => Promise<unknown>) => {
    if (mutationLock.current) return;
    mutationLock.current = true;
    setBusy(true);
    try {
      await action();
      await reload();
      onMutated?.();
      setEditor(null);
      setDeleting(null);
    } catch (cause) {
      toast.error(cause instanceof Error ? cause.message : "分类操作失败");
    } finally {
      mutationLock.current = false;
      setBusy(false);
    }
  };
  const toggle = (id: string) =>
    setExpanded((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const beginEdit = (value: NonNullable<typeof editor>) => {
    editorCancelled.current = false;
    setRootOpen(true);
    if (value.parent)
      setExpanded((previous) => new Set([...previous, value.parent!]));
    setEditor(value);
  };
  const saveEditor = () => {
    if (!editor || editorCancelled.current || mutationLock.current) return;
    const name = editor.name.trim();
    if (!name) {
      setEditor(null);
      return;
    }
    void mutate(async () => {
      if (editor.id) await renameMedcaseCategory(editor.id, name);
      else {
        const result = await createMedcaseCategory(name, editor.parent);
        setActive(result.id);
        if (onChange) onChange([...values, result.id]);
        else onSelect?.(result.id);
      }
    });
  };
  const inlineEditor = (depth: number) => (
    <div className="py-1 pr-1" style={{ paddingLeft: 24 + depth * 14 }}>
      <Input
        key={editor?.id || editor?.parent || "root"}
        autoFocus
        aria-label="分类名称"
        className="h-7 rounded border-primary/40 px-1.5 text-xs"
        maxLength={100}
        value={editor?.name || ""}
        disabled={busy}
        onChange={(event) =>
          setEditor((value) => value && { ...value, name: event.target.value })
        }
        onBlur={saveEditor}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing) return;
          if (event.key === "Enter") {
            event.preventDefault();
            saveEditor();
          }
          if (event.key === "Escape") {
            editorCancelled.current = true;
            setEditor(null);
          }
        }}
      />
    </div>
  );
  const render = (parent: string | null, depth = 0): ReactNode =>
    (children.get(parent) || []).map((node) => {
      const open = expanded.has(node.id);
      const chosen = singleSelection
        ? singleSelection.value === node.id
        : onChange ? values.includes(node.id) : selected === node.id;
      const choose = () => {
        setActive(node.id);
        setExpanded((previous) => new Set([...previous, node.id]));
        onChange
          ? onChange(
              chosen
                ? values.filter((id) => id !== node.id)
                : [...values, node.id],
            )
          : onSelect?.(node.id);
      };
      return (
        <div key={node.id}>
          <div
            className={cn(
              "group flex w-max min-w-full items-center gap-1 rounded-lg py-1 pr-1 text-[12.5px] transition-colors hover:bg-gray-100/80 focus-within:ring-1 focus-within:ring-primary/40",
              chosen && "bg-primary/10 font-medium",
              dragTarget === node.id && "ring-1 ring-primary",
            )}
            style={{ paddingLeft: 6 + depth * 14 }}
            onDragOver={(event) => {
              if (
                onDrop &&
                !disabled &&
                !busy &&
                event.dataTransfer.types.includes(MEDCASE_DND_MIME)
              ) {
                event.preventDefault();
                event.dataTransfer.dropEffect = "copy";
                setDragTarget(node.id);
              }
            }}
            onDragLeave={() => setDragTarget("")}
            onDrop={(event) => {
              event.preventDefault();
              setDragTarget("");
              const id = event.dataTransfer.getData(MEDCASE_DND_MIME);
              if (id && onDrop && !disabled && !busy)
                void mutate(() => onDrop(id, node.id));
            }}
          >
            {children.has(node.id) ? (
              <button
                type="button"
                aria-label={`${open ? "折叠" : "展开"} ${node.name}`}
                aria-expanded={open}
                onClick={() => toggle(node.id)}
              >
                <ChevronRight className={cn("size-3.5", open && "rotate-90")} />
              </button>
            ) : (
              <span className="size-3.5 shrink-0" />
            )}
            {singleSelection ? (
              <label className="flex flex-1 items-center gap-1 whitespace-nowrap">
                <input
                  type="radio"
                  name={radioGroupName}
                  checked={chosen}
                  disabled={disabled || node.id === singleSelection.excludedId}
                  onChange={() => singleSelection.onChange(node.id)}
                  className="size-3.5 shrink-0 accent-primary"
                />
                <span>{node.name}</span>
                {node.id === singleSelection.excludedId && (
                  <span className="text-muted-foreground">（当前分类）</span>
                )}
              </label>
            ) : (
              <>
                {onChange ? (
                  <Checkbox
                    checked={chosen}
                    disabled={disabled || busy}
                    aria-label={`选择分类 ${node.name}`}
                    onCheckedChange={choose}
                  />
                ) : open && children.has(node.id) ? (
                  <FolderOpen className="size-3.5 shrink-0 text-blue-500" />
                ) : (
                  <Folder className="size-3.5 shrink-0 text-blue-500" />
                )}
                <button
                  type="button"
                  disabled={disabled || busy}
                  className="flex-1 whitespace-nowrap text-left"
                  title={node.name}
                  onClick={choose}
                >
                  {node.name}
                </button>
                <span className="flex shrink-0 opacity-100 md:opacity-0 group-hover:opacity-100 group-focus-within:opacity-100">
                  <button
                    type="button"
                    className="p-1"
                    disabled={disabled || busy}
                    aria-label={`在 ${node.name} 下新建`}
                    onClick={() => beginEdit({ parent: node.id, name: "" })}
                  >
                    <Plus className="size-3" />
                  </button>
                  <button
                    type="button"
                    className="p-1"
                    disabled={disabled || busy}
                    aria-label={`重命名 ${node.name}`}
                    onClick={() =>
                      beginEdit({
                        id: node.id,
                        parent: node.parent_id,
                        name: node.name,
                      })
                    }
                  >
                    <Pencil className="size-3" />
                  </button>
                  <button
                    type="button"
                    className="p-1"
                    disabled={disabled || busy}
                    aria-label={`删除分类 ${node.name}`}
                    onClick={() => setDeleting(node)}
                  >
                    <Trash2 className="size-3" />
                  </button>
                </span>
              </>
            )}
          </div>
          {editor?.id === node.id && inlineEditor(depth)}
          {editor &&
            !editor.id &&
            editor.parent === node.id &&
            inlineEditor(depth + 1)}
          {open && render(node.id, depth + 1)}
        </div>
      );
    });
  return (
    <section
      className="flex min-h-0 min-w-0 h-full flex-col overflow-hidden rounded-2xl border border-gray-200/80 bg-background shadow-[0_1px_2px_rgba(0,0,0,0.02)]"
      aria-label={singleSelection ? "目标分类" : "个人病案分类"}
    >
      <div className="flex items-center justify-between border-b px-3 py-2">
        <span className="flex items-center gap-1.5 text-xs font-medium">
          <Tag className="size-3.5 text-muted-foreground" />
          {singleSelection ? "选择目标分类" : "个人分类"}
        </span>
        {!singleSelection && (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={disabled || busy}
            title={
              active !== "all" && categories.some((node) => node.id === active)
                ? "在选中分类下新建"
                : "新建根分类"
            }
            onClick={() =>
              beginEdit({
                parent: categories.some((node) => node.id === active)
                  ? active
                  : null,
                name: "",
              })
            }
          >
            <Plus data-icon="inline-start" />
            新建
          </Button>
        )}
      </div>
      <div
        className="min-w-0 max-h-[min(60vh,520px)] overflow-auto p-1.5"
        role={singleSelection ? "radiogroup" : undefined}
        aria-label={singleSelection ? "目标分类" : undefined}
      >
        <div
          className={cn(
            "flex items-center gap-1 rounded-lg px-1.5 py-1 text-[12.5px]",
            !singleSelection && !onChange && selected === "all" && "bg-primary/10 font-medium",
          )}
        >
          <button
            type="button"
            aria-label={`${rootOpen ? "折叠" : "展开"} 全部`}
            aria-expanded={rootOpen}
            onClick={() => setRootOpen(!rootOpen)}
          >
            <ChevronRight
              className={cn(
                "size-3.5 text-gray-400 transition-transform",
                rootOpen && "rotate-90",
              )}
            />
          </button>
          {rootOpen ? (
            <FolderOpen className="size-3.5 text-blue-500" />
          ) : (
            <Folder className="size-3.5 text-blue-500" />
          )}
          <button
            type="button"
            className="flex-1 text-left"
            disabled={disabled || busy}
            onClick={() => {
              if (singleSelection) {
                setRootOpen(!rootOpen);
              } else {
                setActive("all");
                setRootOpen(true);
                if (!onChange) onSelect?.("all");
              }
            }}
          >
            全部
          </button>
        </div>
        {rootOpen && onSelect && !onChange && (
          <button
            type="button"
            className={cn(
              "w-full rounded px-8 py-1 text-left hover:bg-muted",
              selected === "uncategorized" && "bg-primary/10 font-medium",
            )}
            disabled={disabled || busy}
            onClick={() => {
              setActive("uncategorized");
              onSelect("uncategorized");
            }}
          >
            未分类
          </button>
        )}
        {rootOpen &&
          editor &&
          !editor.id &&
          editor.parent === null &&
          inlineEditor(1)}
        {rootOpen &&
          (loading ? (
            <p role="status" className="p-3 text-xs text-muted-foreground">
              加载分类…
            </p>
          ) : error ? (
            <div role="alert" className="p-2 text-xs">
              {error}
              <Button
                type="button"
                variant="link"
                size="sm"
                onClick={() => void reload()}
              >
                重试
              </Button>
            </div>
          ) : categories.length ? (
            render(null, 1)
          ) : (
            <p className="p-3 text-xs text-muted-foreground">
              {singleSelection ? "暂无可选分类" : "暂无分类，点击新建"}
            </p>
          ))}
      </div>
      <Dialog
        open={!!deleting}
        onOpenChange={(open) => !open && !busy && setDeleting(null)}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>删除分类</DialogTitle>
            <DialogDescription>
              删除「{deleting?.name}」及其子分类，并解除分类关联。病案将保留。
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={() => setDeleting(null)}
            >
              取消
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={busy}
              onClick={() =>
                void mutate(async () => {
                  if (!deleting) return;
                  const removed = new Set([deleting.id]);
                  let size = 0;
                  while (size !== removed.size) {
                    size = removed.size;
                    for (const node of categories)
                      if (node.parent_id && removed.has(node.parent_id))
                        removed.add(node.id);
                  }
                  await deleteMedcaseCategory(deleting.id);
                  onChange?.(values.filter((id) => !removed.has(id)));
                  if (removed.has(active)) setActive("all");
                  if (removed.has(selected)) onSelect?.("all");
                })
              }
            >
              确认删除
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}

export function MedcaseCategorySelector({
  values,
  onChange,
  disabled,
}: {
  values: string[];
  onChange: (ids: string[]) => void;
  disabled?: boolean;
}) {
  const state = useMedcaseCategories();
  return (
    <MedcaseCategoryTree
      {...state}
      values={values}
      onChange={onChange}
      disabled={disabled}
    />
  );
}
