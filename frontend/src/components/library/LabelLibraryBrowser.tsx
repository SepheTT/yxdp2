"use client";

import { useEffect, useState } from 'react';
import { useLibrarySearch } from '@/hooks/use-library-search';
import { Loader2 } from 'lucide-react';
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { DataTablePagination } from '@/components/ui/data-table-pagination';
import { TabsTrigger } from '@/components/ui/tabs';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import {
  getLabelLibraryLabel, getLabelLibraryPackage, listLabelLibraryLabels,
  type LabelLibraryDetail, type LabelLibraryEntry, type LabelLibraryPackage,
} from '@/lib/api';

const LOAD_FAILED = '药品说明书库暂时加载不了，请稍后重试。';
const displayList = (values: (string | null)[]) => values.filter(Boolean).join('、') || '未提供';

export function useLabelLibraryPackage(enabled: boolean) {
  const [info, setInfo] = useState<LabelLibraryPackage | null>(null);
  useEffect(() => {
    if (!enabled) { setInfo(null); return; }
    let cancelled = false;
    void getLabelLibraryPackage().then((value) => {
      if (!cancelled) setInfo(value);
    }).catch(() => {
      if (!cancelled) setInfo({ available: false, package_version: null, data_license: null,
        source_label: null, label_count: 0, reason: LOAD_FAILED });
    });
    return () => { cancelled = true; };
  }, [enabled]);
  return info;
}

export function LabelLibraryTab({ info }: { info: LabelLibraryPackage | null }) {
  return info?.available ? <TabsTrigger value="label_library">药品说明书库</TabsTrigger> : null;
}

export default function LabelLibraryBrowser({ info, initialSearchText = '' }: { info: LabelLibraryPackage; initialSearchText?: string }) {
  const { query: searchQuery, pending: searchPending, inputProps: searchInputProps } = useLibrarySearch(initialSearchText);
  const [query, setQuery] = useState({ q: initialSearchText.trim(), page: 1, pageSize: 20 });
  const [entries, setEntries] = useState<LabelLibraryEntry[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<LabelLibraryDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');

  useEffect(() => {
    if (!searchPending) setQuery((previous) => previous.q === searchQuery ? previous : { ...previous, q: searchQuery, page: 1 });
  }, [searchQuery, searchPending]);

  useEffect(() => {
    if (searchPending || query.q !== searchQuery) return;
    let cancelled = false;
    setLoading(true); setError(''); setEntries([]); setSelectedId(null); setDetail(null);
    void listLabelLibraryLabels(query.q, query.pageSize, (query.page - 1) * query.pageSize).then((result) => {
      if (!cancelled) { setEntries(result.items); setTotal(result.total); }
    }).catch(() => {
      if (!cancelled) { setError(LOAD_FAILED); setTotal(0); }
    }).finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [query, searchQuery, searchPending]);

  useEffect(() => {
    setDetail(null); setDetailError('');
    if (!selectedId) { setDetailLoading(false); return; }
    let cancelled = false;
    setDetailLoading(true);
    void getLabelLibraryLabel(selectedId).then((value) => {
      if (!cancelled) setDetail(value);
    }).catch(() => {
      if (!cancelled) setDetailError('这份说明书暂时打不开，请重新选择或稍后重试。');
    }).finally(() => { if (!cancelled) setDetailLoading(false); });
    return () => { cancelled = true; };
  }, [selectedId]);

  if (!info.available) return null;

  return <section className="flex min-h-0 flex-1 flex-col gap-3" aria-label="药品说明书库">
    <div className="library-page label-library-page">
      <div className="library-main min-w-0">
        <div className="library-pane-header library-main-header">
          <div>
            <div className="library-pane-title">说明书列表</div>
            <p className="library-pane-description">共 {info.label_count} 份说明书</p>
            <AdminTechnicalDetails>{() => <p>{[info.source_label, info.package_version, info.data_license].filter(Boolean).join(" · ")}</p>}</AdminTechnicalDetails>
          </div>
        </div>
        <div className="file-table-container" aria-busy={loading}>
          <div className="file-table-toolbar">
            <Input aria-label="搜索说明书" {...searchInputProps}
              placeholder="搜索名称、成分或批准文号" className="h-8 w-[160px] text-caption-light" />
          </div>
          {loading ? <div role="status" aria-label="正在查找说明书" className="flex justify-center py-12">
            <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
          </div>
            : error ? <p role="alert" className="flex justify-center py-12 text-caption-light text-muted-foreground">{error}</p>
            : entries.length === 0 ? <p role="status" className="flex justify-center py-12 text-caption-light text-muted-foreground">没有找到说明书，换个关键词试试。</p>
            : <>
            <div className="file-table-scroll">
            <Table aria-label="说明书列表" className="text-caption-light min-w-[600px]">
              <TableHeader><TableRow>{['通用名', '商品名', '厂家', '规格', '批准文号'].map((name) =>
                <TableHead key={name}>{name}</TableHead>)}</TableRow></TableHeader>
              <TableBody>{entries.map((entry) => <TableRow key={entry.label_id}
                data-state={selectedId === entry.label_id ? 'selected' : undefined}
                className={`cursor-pointer hover:bg-secondary${selectedId === entry.label_id ? ' bg-secondary' : ''}`}
                onClick={() => setSelectedId(entry.label_id)}>
                <TableCell><button type="button" className="text-left font-medium underline-offset-4 hover:underline"
                  onClick={(event) => { event.stopPropagation(); setSelectedId(entry.label_id); }}>
                  {entry.generic_name || '未提供通用名'}</button></TableCell>
                <TableCell>{entry.trade_name || '未提供'}</TableCell>
                <TableCell>{entry.manufacturer || '未提供'}</TableCell>
                <TableCell>{displayList(entry.specs)}</TableCell>
                <TableCell>{displayList(entry.approvals)}</TableCell>
              </TableRow>)}</TableBody>
            </Table>
            </div>
            <DataTablePagination page={query.page} pageSize={query.pageSize} total={total}
              onPageChange={(page) => setQuery((previous) => ({ ...previous, page }))}
              onPageSizeChange={(pageSize) => setQuery((previous) => ({ ...previous, pageSize, page: 1 }))}
              pageSizeOptions={[10, 20, 50]} />
            </>}
        </div>
      </div>
      <aside className="library-detail min-w-0" aria-label="说明书详情">
        <div className="library-pane-header">
          <div className="library-pane-title">说明书详情</div>
          {selectedId ? <Button variant="ghost" size="sm" onClick={() => setSelectedId(null)}>关闭详情</Button> : null}
        </div>
        <div className="file-detail-panel text-caption-light">
          {detailLoading ? <div role="status" aria-label="正在打开说明书" className="flex justify-center py-12">
            <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
          </div>
            : detailError ? <p role="alert">{detailError}</p>
            : detail ? <>
              <h2 className="file-detail-title">{detail.generic_name || '未提供通用名'}</h2>
              <AdminTechnicalDetails>{() => <p>数据包版本 {detail.package_version}</p>}</AdminTechnicalDetails>
              <dl className="grid grid-cols-[5rem_1fr] gap-x-4 gap-y-1.5 text-caption-light">
                {([
                  ['商品名', detail.trade_name], ['英文名', detail.english_name], ['厂家', detail.manufacturer],
                  ['持有人', detail.holder], ['剂型', detail.dosage_form], ['规格', displayList(detail.specs)],
                  ['批准文号', displayList(detail.approvals)], ['核准日期', detail.approved_at],
                  ['修订日期', detail.revised_at],
                  ['成分', displayList(detail.ingredients.map((item) => item.name || item.english_name))],
                ] as const).map(([name, value]) => <div key={name} className="contents">
                  <dt className="text-muted-foreground">{name}</dt><dd className="min-w-0 break-words whitespace-pre-wrap">{value || '未提供'}</dd>
                </div>)}
              </dl>
              {detail.source_metadata ? <details className="file-detail-metadata">
                <summary className="file-detail-metadata-summary">来源参考（仅供查阅）</summary>
                <dl className="file-detail-metadata-body space-y-2">
                  {([
                    ['来源网站分类', detail.source_metadata.source_category],
                    ['分类树参考', detail.source_metadata.classification_tree_reference],
                    ['规格拆分', detail.source_metadata.specification_variants.join('、')],
                  ] as const).filter(([, value]) => value).map(([name, value]) => <div key={name}>
                    <dt className="text-muted-foreground">{name}</dt>
                    <dd className="whitespace-pre-wrap break-words">{value}</dd>
                  </div>)}
                </dl>
              </details> : null}
              {detail.sections.length === 0 ? <p>这份说明书没有章节内容。</p> : detail.sections.map((section) =>
                <details open key={`${detail.label_id}:${section.section}`} className="file-detail-metadata">
                  <summary className="file-detail-metadata-summary">{section.section}</summary>
                  {section.items.length > 0 ? <ol className="file-detail-metadata-body list-decimal space-y-3 pl-5">
                    {section.items.map((item) => <li key={item.item_no}>
                      {item.content ? <p className="whitespace-pre-wrap break-words text-caption-light">{item.content}</p> : null}
                      {item.table_rows.length > 0 ? <Table aria-label={`${section.section}表格`} className="my-2 text-caption-light">
                        <TableBody>{item.table_rows.map((row, rowIndex) => <TableRow key={rowIndex}>
                          {row.map((cell, cellIndex) => <TableCell key={cellIndex} className="whitespace-pre-wrap break-words border">{cell}</TableCell>)}
                        </TableRow>)}</TableBody>
                      </Table> : null}
                    </li>)}
                  </ol> : <p className="file-detail-metadata-body whitespace-pre-wrap break-words text-caption-light">{section.text || '本章节没有正文。'}</p>}
                </details>)}
            </> : <p className="text-caption-light text-muted-foreground">选择一份说明书查看原文。</p>}
        </div>
      </aside>
    </div>
  </section>;
}
