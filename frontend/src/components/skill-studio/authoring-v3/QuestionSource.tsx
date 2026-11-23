"use client";
import { useEffect, useRef, useState } from "react";
import { getLibraryParsedContent, type LibraryParsedContentPage, type LibraryParsedContentItem, type QuestionSource as Source } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { formError } from "./use-authoring-form";
import { questionnaireDigest, sourceItemSnapshot } from "./questionnaire-model";

/** Only real bound paragraphs are selectable. Titles and filenames are not evidence. */
export function QuestionSource({fileIds, names, onSelect, groupMode=false}: {fileIds: string[]; names: Record<string, string>; onSelect: (source: Source) => void; groupMode?: boolean}) {
  const [fileId, setFileId] = useState('');
  const [page, setPage] = useState<LibraryParsedContentPage | null>(null);
  const [items, setItems] = useState<LibraryParsedContentItem[]>([]);
  const [selected, setSelected] = useState('');
  const [contexts, setContexts] = useState<string[]>([]);
  const [applicability, setApplicability] = useState('');
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const serial = useRef(0);
  useEffect(() => () => { serial.current++; }, []);
  async function load(id: string, more = false) {
    const seq = ++serial.current;
    setBusy(true); setError('');
    if (!more) { setPage(null); setItems([]); setSelected(''); setContexts([]); setChecked(false); }
    try {
      const next = await getLibraryParsedContent(id, {kind: 'text', limit: 50, ...(more && page?.next_cursor ? {cursor: page.next_cursor} : {})});
      if (seq !== serial.current) return;
      setPage(next); setItems(previous => more ? [...previous, ...next.items] : next.items);
    } catch (e) { if (seq === serial.current) setError(formError(e)); }
    finally { if (seq === serial.current) setBusy(false); }
  }
  async function choose() {
    const item = items.find(i => i.id === selected);
    if (!item || !page || page.state !== 'ready' || page.next_cursor || (!groupMode && !checked)) return;
    const seq = serial.current;
    setBusy(true);
    try {
      const source: Source = {kind: 'source_text', fragment: item.text || '', original_text: item.text || '',
        file_id: fileId, document_id: page.document_id || page.source_document_id,
        parse_run_id: page.parse_run_id || null, document_ir_hash: page.document_ir_hash || await questionnaireDigest(items.map(sourceItemSnapshot)),
        item_id: item.id, item_hash: await questionnaireDigest(sourceItemSnapshot(item)),
        context_item_ids: contexts, context_hash: await questionnaireDigest(contexts.map(id => sourceItemSnapshot(items.find(i => i.id === id)!))),
        context_checked: !groupMode, applicability};
      if (seq === serial.current) {
        onSelect(source);
        setApplicability('');
        setChecked(false);
      }
    } finally {setBusy(false);}
  }
  return <fieldset data-authoring-staged={applicability ? "pending" : ""} className="space-y-3 rounded border p-3"><legend>核对实际原条款</legend>
    <label className="block">已绑定的依据资料<select aria-label="选择原文资料" className="ml-2 max-w-full rounded border p-2" value={fileId}
      onChange={e => { setFileId(e.target.value); if (e.target.value) void load(e.target.value); else {serial.current++; setPage(null);setItems([]);} }}>
      <option value="">请选择</option>{fileIds.map(id => <option key={id} value={id}>{names[id] || '已绑定资料'}</option>)}</select></label>
    {!fileIds.length && <p>尚未绑定可引用资料。可以按作者规定填写，或先留待定。</p>}
    {busy && <p role="status">正在读取原文…</p>}
    {error && <p role="alert">{error}</p>}
    {page && <><p className="break-all text-sm">{groupMode?'已绑定当前资料版本':'资料版本：'+(page.parse_run_id || page.document_ir_hash || '内容摘要核对')}；状态：{page.state === 'ready' ? '当前原文可读' : '材料不完整，不能确认'}</p>
      <p className="text-sm">逐字核对正文，并展开相关前提、表头和脚注；没有读到必要上下文时请留待定。</p>
      <div className="max-h-80 space-y-3 overflow-y-auto">{items.map((item,index) => <article key={item.id} className="rounded border p-3">
        <label className="flex gap-2"><input type="radio" name="source-clause" checked={selected === item.id} onChange={() => {serial.current++;setSelected(item.id);setChecked(false);}} />
          <span>采用此条款 · 第 {item.page_no ?? '未知'} 页 · {groupMode?'原文段落 '+(index+1):item.id}</span></label>
        <pre className="whitespace-pre-wrap break-words text-sm">{item.text}</pre>
        <label className="flex gap-2"><input type="checkbox" checked={contexts.includes(item.id)} onChange={e => {
          serial.current++;setContexts(v => e.target.checked ? [...v, item.id] : v.filter(id => id !== item.id));setChecked(false);
        }} />这段也是必要前提或相关上下文</label>
      </article>)}</div>
      {page.next_cursor && <Button variant="outline" disabled={busy} onClick={() => void load(fileId, true)}>继续读取原文</Button>}
      {page.next_cursor && <p>原文尚未读完，请继续读取后再核对上下文。</p>}
      <label className="block">此条款适用于本题的范围和前提<textarea className="mt-1 w-full rounded border p-2" value={applicability} onChange={e => {serial.current++;setApplicability(e.target.value);setChecked(false);}} /></label>
      {!groupMode && <label className="flex gap-2"><input type="checkbox" checked={checked} onChange={e => {serial.current++;setChecked(e.target.checked);}} />我已核对所需前提、例外、表头与脚注的作用范围；必要上下文均已选中</label>}
      {groupMode && <p>选取只保存候选。原文、必要上下文、适用说明与采用名单在本表最终确认时一并核对。</p>}
      <Button disabled={busy || !!page.next_cursor || !selected || (!groupMode && !checked) || !applicability.trim() || page.state !== 'ready'} onClick={() => void choose().catch(() => setError('原文暂时无法选取，请重新读取。'))}>将原条款放入本题候选</Button>
    </>}
  </fieldset>;
}
