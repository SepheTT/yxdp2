import { useEffect, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { CalculationObjects } from "@/components/skill-run/packet-result/CalculationObjects";
import type { CalculationObject } from "@/components/skill-run/CheckItemsReport";
import type { WorkspaceTarget } from "@/lib/api";
import { WorkspaceRecordPicker } from "./WorkspaceRecordPicker";

export const calculationQuoteLabels = {
  scope: "纳入和排除的原话（必填）",
  time: "开始、停止和执行日期的原话（必填）",
  group: "怎么合并和分段的原话（必填）",
  dose: "怎么算每日剂量的原话",
  comparison: "哪些记录用来对照的原话",
  missing: "怎么处理缺失信息的原话",
};
export type CalculationQuote = keyof typeof calculationQuoteLabels;

type Match = { name:string; mode:"contains" | "eq"; route:string };
type GroupedMatch = Match & { group:string; form:string };
type Category = "no_concern" | "issue" | "manual_required";
type LabelCategories = Record<string, Category>;
type Choices = {
  source_id:string; sample_version_id:string;
  include:GroupedMatch[]; exclude:Match[]; comparison:GroupedMatch[]; comparison_aspect:string | null;
  unmatched:"exclude" | "pending";
  start:"same_day" | "next_day"; temporary:"execution" | "start"; immediate_frequency:string[];
  include_end:boolean; use_discharge:boolean; gap_days:number; same_day:"count_each" | "one_per_date";
  daily_dose:{aspect:string; unit:string; frequencies:Record<string, string>} | null; day_count_aspects:string[];
};
type Preview = {hash:string; objects:CalculationObject[]; input_rows:number; previous?:CalculationObject[];
  scope_counts?:{include:number; exclude:number; pending:number}};
export type CalculationOptions = {
  choices?:Choices | null; sources:{id:string; label:string}[]; label_categories?:LabelCategories | null;
};
const initial: Choices = {
  source_id:"", sample_version_id:"", include:[], exclude:[], comparison:[], comparison_aspect:null,
  unmatched:"pending", start:"same_day", temporary:"execution", immediate_frequency:[],
  include_end:true, use_discharge:false, gap_days:0, same_day:"count_each",
  daily_dose:null, day_count_aspects:[],
};
const inputStyle = "block w-full rounded-md border bg-background p-2";
const split = (text:string) => text.split(/[、，,\n]/).map(part => part.trim()).filter(Boolean);
const categories = {no_concern:'正常', issue:'有问题', manual_required:'需人工'} as const;

function ChoiceField({title, children}:{title:string; children:ReactNode}) {
  return <label className="block text-sm">{title}{children}</label>;
}

function MatchRows<T extends Match>({title, rows, blank, onChange}: {
  title:string; rows:T[]; blank:T; onChange:(rows:T[]) => void;
}) {
  function update(index:number, change:Partial<T>) {
    onChange(rows.map((row, i) => i === index ? {...row, ...change} : row));
  }
  return <fieldset className="space-y-2">
    <legend className="font-medium">{title}</legend>
    {rows.map((row, index) => <div key={index} className="grid grid-cols-3 gap-2 rounded border p-3">
      <ChoiceField title="名称或关键词"><input className={inputStyle} value={row.name} maxLength={100}
        onChange={e => update(index, {name:e.target.value} as Partial<T>)} /></ChoiceField>
      <ChoiceField title="名称怎么匹配"><select className={inputStyle} value={row.mode}
        onChange={e => update(index, {mode:e.target.value as Match['mode']} as Partial<T>)}>
        <option value="contains">包含这段文字</option><option value="eq">名称完全相同</option>
      </select></ChoiceField>
      <ChoiceField title="原文给药途径（可留空）"><input className={inputStyle} value={row.route} maxLength={100}
        onChange={e => update(index, {route:e.target.value} as Partial<T>)} /></ChoiceField>
      {"group" in row && "form" in row && <>
        <ChoiceField title="归到哪个品种"><input className={inputStyle} value={String(row.group)} maxLength={100}
          onChange={e => update(index, {group:e.target.value} as unknown as Partial<T>)} /></ChoiceField>
        <ChoiceField title="归到哪个剂型"><input className={inputStyle} value={String(row.form)} maxLength={100}
          onChange={e => update(index, {form:e.target.value} as unknown as Partial<T>)} /></ChoiceField>
      </>}
      <Button type="button" variant="ghost" onClick={() => onChange(rows.filter((_, i) => i !== index))}>移除这条规则</Button>
    </div>)}
    <Button type="button" variant="outline" disabled={rows.length >= 40}
      onClick={() => onChange([...rows, {...blank}])}>添加{title}</Button>
  </fieldset>;
}

export function CalculationConfiguration({options, aspects, labels, workspaceRevision, base, disabled, onChange, onPreview, onConfirm}: {
  options:CalculationOptions; aspects:{id:string; label:string}[]; labels:{id:string; word:string}[];
  workspaceRevision?:number; base?:WorkspaceTarget; disabled:boolean; onChange:()=>void;
  onPreview:(choices:Choices) => Promise<Preview | null>;
  onConfirm:(choices:Choices, hash:string, labels:LabelCategories) => Promise<void>;
}) {
  const [choices, setChoices] = useState(options.choices || initial);
  const [labelCategories, setCategories] = useState<LabelCategories>(options.label_categories || {});
  const [pickedLabel, setPickedLabel] = useState("");
  const [picker, setPicker] = useState(false);
  const [preview, setPreview] = useState<Preview>();
  const [frequencies, setFrequencies] = useState("");
  const [immediate, setImmediate] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setPreview(undefined);
    if (options.choices) {
      setChoices(options.choices);
      setImmediate(options.choices.immediate_frequency.join("、"));
      setFrequencies(Object.entries(options.choices.daily_dose?.frequencies || {}).map(pair => pair.join("=")).join("\n"));
    }
    setCategories(options.label_categories || {});
  }, [workspaceRevision]);

  function change(patch:Partial<Choices>) {
    setChoices(current => ({...current, ...patch}));
    setPreview(undefined);
    onChange();
  }
  function changesWithFrequencies():Choices {
    const pairs = split(frequencies).map(line => line.split(/[=＝]/).map(word => word.trim()));
    return {...choices, immediate_frequency:split(immediate),
      daily_dose:choices.daily_dose && {...choices.daily_dose,
        frequencies:Object.fromEntries(pairs.filter(parts => parts.length === 2 && parts.every(Boolean)))}};
  }
  const scopeBlank:Match = {name:"", mode:"contains", route:""};
  const groupBlank:GroupedMatch = {...scopeBlank, group:"", form:""};
  const categoryFor = (id:string, word:string) => labelCategories[id] ||
    Object.entries(categories).find(([, value]) => value === word)?.[0] as Category | undefined;
  const categoriesReady = labels.every(label => !!categoryFor(label.id, label.word));
  const ready = !!choices.source_id && !!choices.sample_version_id && choices.include.length > 0;
  const optionsForChecks = () => <><option value="">选择检查项</option>{aspects.map(aspect =>
    <option value={aspect.id} key={aspect.id}>{aspect.label}</option>)}</>;
  async function run(callback:() => Promise<void>) {
    setBusy(true);
    try { await callback(); } catch { /* The owning workspace shows the request error. */ }
    finally { setBusy(false); }
  }

  return <section aria-label="核对计算口径" className="space-y-3">
    <h3 className="text-lg font-semibold">核对计算口径</h3>
    {!options.sources.length ? <p>当前没有可逐行读取的院内原始医嘱类别。</p> : <fieldset disabled={disabled || busy} className="space-y-4">
      <ChoiceField title="读取哪类原始记录"><select className={inputStyle} value={choices.source_id}
        onChange={e => change({source_id:e.target.value})}>
        <option value="">选择记录类别</option>
        {options.sources.map(source => <option key={source.id} value={source.id}>{source.label}</option>)}
      </select></ChoiceField>
      <div className="flex items-center gap-2">
        <Button type="button" variant="outline" onClick={() => setPicker(true)} disabled={!!base && !!choices.sample_version_id}>选择试用病历</Button>
        {choices.sample_version_id && <span className="text-sm">{pickedLabel || "已选试用病历"}</span>}
      </div>
      <MatchRows title="纳入规则" rows={choices.include} blank={groupBlank} onChange={include => change({include})}/>
      <MatchRows title="排除规则" rows={choices.exclude} blank={scopeBlank} onChange={exclude => change({exclude})}/>
      <MatchRows title="对照规则" rows={choices.comparison} blank={groupBlank}
        onChange={comparison => change({comparison, comparison_aspect:comparison.length ? choices.comparison_aspect : null})}/>
      {!!choices.comparison.length && <ChoiceField title="哪项检查用对照记录"><select className={inputStyle}
        value={choices.comparison_aspect || ""} onChange={e => change({comparison_aspect:e.target.value || null})}>
        {optionsForChecks()}
      </select></ChoiceField>}
      <div className="grid grid-cols-2 gap-3">
        <ChoiceField title="未命中规则的记录"><select className={inputStyle} value={choices.unmatched}
          onChange={e => change({unmatched:e.target.value as Choices['unmatched']})}>
          <option value="pending">保留待核</option><option value="exclude">排除</option>
        </select></ChoiceField>
        <ChoiceField title="长期医嘱从哪天算"><select className={inputStyle} value={choices.start}
          onChange={e => change({start:e.target.value as Choices['start']})}>
          <option value="same_day">开始当天</option><option value="next_day">开始次日</option>
        </select></ChoiceField>
        <ChoiceField title="临时医嘱按哪个日期"><select className={inputStyle} value={choices.temporary}
          onChange={e => change({temporary:e.target.value as Choices['temporary']})}>
          <option value="execution">执行日期</option><option value="start">医嘱开始日期</option>
        </select></ChoiceField>
        <ChoiceField title="哪些长期频次从当天算"><input className={inputStyle} value={immediate}
          disabled={choices.start !== "next_day"} onChange={e => {setImmediate(e.target.value); change({});}}/></ChoiceField>
        <ChoiceField title="同日多条记录"><select className={inputStyle} value={choices.same_day}
          onChange={e => change({same_day:e.target.value as Choices['same_day']})}>
          <option value="count_each">各算一次</option><option value="one_per_date">同日只算一次</option>
        </select></ChoiceField>
        <ChoiceField title="允许合并的最长空档（天）"><input className={inputStyle} type="number" min={0} max={366}
          value={choices.gap_days} onChange={e => change({gap_days:Number(e.target.value)})}/></ChoiceField>
      </div>
      <label className="block text-sm"><input type="checkbox" checked={choices.include_end}
        onChange={e => change({include_end:e.target.checked})}/> 算上停止当天</label>
      <label className="block text-sm"><input type="checkbox" checked={choices.use_discharge}
        onChange={e => change({use_discharge:e.target.checked})}/> 缺停止日期时，允许用原文可核对的出院日期</label>
      <fieldset><legend className="font-medium">需要按天数核对的检查项</legend>
        {aspects.map(aspect => <label className="mr-3 text-sm" key={aspect.id}><input type="checkbox"
          checked={choices.day_count_aspects.includes(aspect.id)} onChange={e => change({day_count_aspects:e.target.checked
            ? [...choices.day_count_aspects, aspect.id] : choices.day_count_aspects.filter(id => id !== aspect.id)})}/> {aspect.label}</label>)}
      </fieldset>
      <label className="block text-sm"><input type="checkbox" checked={!!choices.daily_dose}
        onChange={e => change({daily_dose:e.target.checked ? {aspect:"", unit:"", frequencies:{}} : null})}/> 计算每日总剂量</label>
      {choices.daily_dose && <div className="grid grid-cols-3 gap-3">
        <ChoiceField title="哪项检查使用每日剂量"><select className={inputStyle} value={choices.daily_dose.aspect}
          onChange={e => change({daily_dose:{...choices.daily_dose!, aspect:e.target.value}})}>{optionsForChecks()}</select></ChoiceField>
        <ChoiceField title="原文要用哪种单位"><input className={inputStyle} value={choices.daily_dose.unit}
          onChange={e => change({daily_dose:{...choices.daily_dose!, unit:e.target.value}})}/></ChoiceField>
        <ChoiceField title="频次对应次数（例如 QD=1，每行一个）"><textarea className={inputStyle}
          value={frequencies} onChange={e => {setFrequencies(e.target.value); change({});}}/></ChoiceField>
      </div>}
      {labels.map(label => <ChoiceField key={label.id} title={`“${label.word}”显示为`}>
        <select className={inputStyle} value={categoryFor(label.id, label.word) || ""} onChange={e => {
          setCategories({...labelCategories, [label.id]:e.target.value as Category}); onChange();
        }}>
          <option value="">选择结论类别</option>
          {Object.entries(categories).map(([id, label]) => <option value={id} key={id}>{label}</option>)}
        </select>
      </ChoiceField>)}
      <Button type="button" variant="outline" disabled={!ready} onClick={() => void run(async () => {
        setPreview((await onPreview(changesWithFrequencies())) || undefined);
      })}>先试算</Button>
      {preview && <>
        <p role="status">读取 {preview.input_rows} 条原始记录，形成 {preview.objects.length} 个分段。</p>
        {preview.scope_counts && <p className="text-sm">纳入 {preview.scope_counts.include} 条 ·
          排除 {preview.scope_counts.exclude} 条 · 范围待核 {preview.scope_counts.pending} 条</p>}
        {preview.previous ? <div className="grid grid-cols-2 gap-4">
          <div><p className="font-medium">上一版的计算</p><CalculationObjects objects={preview.previous}/></div>
          <div><p className="font-medium">按本次口径重算</p><CalculationObjects objects={preview.objects}/></div>
        </div> : <CalculationObjects objects={preview.objects}/>}
        <Button type="button" disabled={!categoriesReady} onClick={() => void run(async () => {
          await onConfirm(changesWithFrequencies(), preview.hash,
            Object.fromEntries(labels.map(label => [label.id, categoryFor(label.id, label.word)!])));
        })}>确认计算口径和试用病历</Button>
      </>}
    </fieldset>}
    {picker && <WorkspaceRecordPicker open onClose={() => setPicker(false)} onSelect={choice => {
      setPickedLabel(choice.label);
      change({sample_version_id:choice.revision});
      setPicker(false);
    }}/>}
  </section>;
}
