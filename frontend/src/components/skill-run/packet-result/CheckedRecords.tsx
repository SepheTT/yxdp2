"use client";
import {useState} from 'react';
import {Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle} from '@/components/ui/dialog';
import {MarkedText} from '@/components/result-view/MarkedText';
import {resultStatus, resultVisibility} from '@/lib/result-visibility';
import type {CheckItem, CheckItemsReportValue} from '../CheckItemsReport';
import {displayProse, objectDates, objectHandleLabels} from '../packet-result-model';
import {packetCategory, packetLabels, type PacketCategory} from '../packet-result-presentation';
import {SourceCard} from './ItemDetail';

export function CheckedRecords({report}: {report: CheckItemsReportValue}) {
  const [selection, setSelection] = useState<CheckItem | null>(null);
  const [trigger, setTrigger] = useState<HTMLButtonElement | null>(null);
  if (!report.encounter_ref || report.table_review_contract || !report.items.length) return null;
  const layered = report.evidence_policy === 'layered_evidence/v1' || !!report.coverage_snapshot?.packet_v2;
  const category = (item: CheckItem): PacketCategory => {
    if (layered) return packetCategory(item);
    const status = resultStatus(item);
    return status === 'out_of_scope' ? 'not_applicable' : status as PacketCategory;
  };
  if (!resultVisibility(report.items, report.display, category).counts.no_concern) return null;

  const names = new Map<string, string>();
  const aspects = new Map<string, string>();
  const items = new Map<string, Map<string, CheckItem>>();
  for (const item of report.items) {
    names.set(item.object_id, item.object_name || names.get(item.object_id) || '未命名记录');
    aspects.set(item.check_id, item.check_label);
    if (!items.has(item.object_id)) items.set(item.object_id, new Map());
    items.get(item.object_id)!.set(item.check_id, item);
  }
  const snapshot = report.coverage_snapshot;
  const objects = [...new Set([...(snapshot?.object_ids || []), ...names.keys()])].filter(id => items.has(id));
  const checks = [...new Set([...(snapshot?.check_ids || []), ...aspects.keys()])].filter(id => aspects.has(id));
  const dates = objectDates(report);
  const medication = objects.every(id => {
    const object = snapshot?.objects?.find(row => row.object_id === id);
    return !!object?.members?.length && object.members.every(member => member.data_type === 'MEDICATION');
  });

  return <>
    <details className="rounded-lg border border-faint bg-surface">
      <summary className="cursor-pointer px-4 py-3 font-medium text-primary">
        本次检查了哪些{medication ? '用药' : '记录'} <span className="ml-2 text-sm font-normal text-muted-foreground">{objects.length} 条</span>
      </summary>
      <div className="overflow-x-auto border-t border-faint">
        <table className="w-full border-collapse text-left text-sm">
          <thead className="bg-surface-subtle"><tr>
            <th scope="col" className="min-w-44 p-3">{medication ? '用药名称' : '记录名称'}</th>
            <th scope="col" className="min-w-28 p-3">记录日期</th>
            {checks.map(id => <th key={id} scope="col" className="min-w-28 p-3">{aspects.get(id)}</th>)}
          </tr></thead>
          <tbody>{objects.map(id => <tr key={id} className="border-t border-faint">
            <th scope="row" className="p-3 font-medium">{names.get(id)}</th>
            <td className="p-3">{dates.get(id) || '日期未记录'}</td>
            {checks.map(check => {
              const item = items.get(id)?.get(check);
              return <td key={check} className="p-3 align-top">{item ? <>
                <p>{packetLabels[category(item)]}</p>
                {(item.reason || item.basis.length > 0) && <button type="button" className="mt-1 text-primary underline"
                  aria-label={`查看${names.get(id)} ${dates.get(id) || '日期未记录'} ${item.check_label}的原因和出处`}
                  onClick={event => {setTrigger(event.currentTarget);setSelection(item);}}>原因和出处</button>}
                {item.basis.length === 0 && <p className="text-xs text-muted-foreground">该项无已存出处</p>}
              </> : '该项无检查记录'}</td>;
            })}
          </tr>)}</tbody>
        </table>
      </div>
    </details>
    <Dialog open={!!selection} onOpenChange={open => {if (!open) setSelection(null);}}>
      {selection && <DialogContent className="max-h-[80vh] max-w-[650px] overflow-y-auto"
        onCloseAutoFocus={event => {event.preventDefault();trigger?.focus();}}>
        <DialogHeader>
          <DialogTitle>{selection.check_label} · {packetLabels[category(selection)]}</DialogTitle>
          <DialogDescription>{names.get(selection.object_id)} · {dates.get(selection.object_id) || '日期未记录'}</DialogDescription>
        </DialogHeader>
        <section className="space-y-2">
          <h3 className="font-medium">本项原因</h3>
          <p className="whitespace-pre-wrap"><MarkedText text={displayProse(selection.reason || '该项未记录原因', selection, report, objectHandleLabels(report))} /></p>
        </section>
        <section className="pr-report space-y-2" aria-label="本项出处">
          <h3 className="font-medium">本项出处</h3>
          {selection.basis.length ? selection.basis.map((basis, index) =>
            <SourceCard key={index} basis={basis} item={selection} report={report}/>) : <p>该项无已存出处。</p>}
        </section>
      </DialogContent>}
    </Dialog>
  </>;
}
