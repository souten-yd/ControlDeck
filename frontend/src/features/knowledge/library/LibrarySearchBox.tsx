/** 全分類をまたぐ検索窓。押すと最近見た文書、打つと候補（分類の札・どこに当たったか）を先に出す。
 *  番号がぴったり一致した文書は Enter でそのまま開く。一覧はこの窓の言葉に合わせてすぐ絞られる（親が持つ）。 */
import { useEffect, useId, useRef, useState } from "react";
import type { LibraryItem } from "../../../api/knowledge";
import { IconSearch, IconX } from "../../../components/icons";
import { CategoryBadge, Highlight, useRecent } from "./parts";

interface Option { ref: string; title: string; number: string; category: string; item?: LibraryItem }

export function LibrarySearchBox({ value, onChange, candidates, loading, onOpen }: {
  value: string;
  onChange: (value: string) => void;
  /** いまの言葉の候補（全分類の上位）。言葉が空なら使わない */
  candidates: LibraryItem[];
  loading: boolean;
  onOpen: (ref: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const box = useRef<HTMLDivElement | null>(null);
  const input = useRef<HTMLInputElement | null>(null);
  const listId = useId();
  const recent = useRecent();
  const typed = value.trim() !== "";
  const options: Option[] = typed
    ? candidates.map((c) => ({ ref: c.ref, title: c.title_ja || c.title, number: c.number, category: c.category, item: c }))
    : recent;
  useEffect(() => setActive(-1), [value, open]);
  const exact = typed && !loading ? candidates.find((c) => c.hit?.exact) : undefined;
  const pick = (ref: string) => { setOpen(false); input.current?.blur(); onOpen(ref); };
  const onKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.nativeEvent.isComposing) return;   // 日本語の変換の確定の Enter では動かさない
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setOpen(true);
      const n = options.length;
      if (n) setActive((i) => (e.key === "ArrowDown" ? (i + 1) % n : i <= 0 ? n - 1 : i - 1));
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (active >= 0 && options[active]) pick(options[active].ref);
      else if (exact) pick(exact.ref);
      else { setOpen(false); input.current?.blur(); }
    } else if (e.key === "Escape" && open) {
      e.stopPropagation();
      setOpen(false);
    }
  };
  return (
    <div ref={box} className="relative" onBlur={(e) => { if (!box.current?.contains(e.relatedTarget as Node | null)) setOpen(false); }}>
      <div className="flex min-h-12 items-center gap-2 rounded-2xl border border-zinc-300 bg-white px-3 shadow-sm focus-within:border-accent-500 focus-within:ring-2 focus-within:ring-accent-500/20 dark:border-zinc-700 dark:bg-zinc-900">
        <span className="shrink-0 text-lg text-zinc-400"><IconSearch /></span>
        <input ref={input} type="search" role="combobox" aria-expanded={open} aria-controls={listId} aria-autocomplete="list" aria-label="文書を探す"
          aria-activedescendant={active >= 0 ? `${listId}-${active}` : undefined}
          value={value} onChange={(e) => { onChange(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)} onKeyDown={onKey}
          placeholder="言葉・番号・出願人で探す（例: US6285999B1、AC 20-115D）" enterKeyHint="search" autoComplete="off"
          className="min-w-0 flex-1 bg-transparent py-2 text-sm outline-none placeholder:text-zinc-400 [&::-webkit-search-cancel-button]:hidden" />
        {value && (
          <button type="button" aria-label="検索語を消す" onClick={() => { onChange(""); input.current?.focus(); }}
            className="grid h-9 w-9 shrink-0 place-items-center rounded-full text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"><IconX /></button>
        )}
      </div>
      {open && (typed || recent.length > 0) && (
        <div id={listId} role="listbox" aria-label={typed ? "候補" : "最近見た文書"} data-testid="library-suggest"
          className="absolute inset-x-0 top-full z-30 mt-1 max-h-[60dvh] overflow-y-auto rounded-2xl border border-zinc-200 bg-white p-1.5 shadow-xl dark:border-zinc-700 dark:bg-zinc-900">
          <p className="px-2 pb-1 pt-1.5 text-[11px] font-medium text-zinc-500">{typed ? "候補（全ての分類から）" : "最近見た文書"}</p>
          {typed && options.length === 0 && (
            <p className="px-2 py-3 text-sm text-zinc-500">{loading ? "探しています…" : "当たる文書はありません"}</p>
          )}
          {options.map((o, i) => (
            <button key={o.ref} id={`${listId}-${i}`} type="button" role="option" aria-selected={i === active}
              onMouseDown={(e) => e.preventDefault()} onMouseEnter={() => setActive(i)} onClick={() => pick(o.ref)}
              className={`flex min-h-11 w-full items-start gap-2 rounded-xl px-2 py-2 text-left ${i === active ? "bg-accent-600/10" : ""}`}>
              <span className="mt-0.5"><CategoryBadge category={o.category} /></span>
              <span className="min-w-0 flex-1">
                <span className="flex items-baseline gap-2">
                  {o.number && <span className="num shrink-0 font-mono text-xs text-zinc-600 dark:text-zinc-300">{o.number}</span>}
                  <span className="min-w-0 flex-1 truncate text-sm font-medium">{o.title}</span>
                </span>
                {o.item?.hit && (o.item.hit.exact ? (
                  <span className="mt-0.5 block text-xs font-medium text-accent-700 dark:text-accent-300">番号が一致 · Enter で開く</span>
                ) : o.item.hit.text && (
                  <span className="mt-0.5 block truncate text-xs text-zinc-500">
                    <span className="mr-1.5 rounded bg-zinc-100 px-1 py-px text-[10px] text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">{o.item.hit.field}{o.item.hit.page ? ` p.${o.item.hit.page}` : ""}</span>
                    <Highlight text={o.item.hit.text} query={value} />
                  </span>
                ))}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
