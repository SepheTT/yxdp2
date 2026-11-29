"use client";

import {useState} from 'react';
import {Button} from '@/components/ui/button';
import {Input} from '@/components/ui/input';
import {Textarea} from '@/components/ui/textarea';
import {Dialog,DialogContent,DialogDescription,DialogFooter,DialogHeader,DialogTitle} from '@/components/ui/dialog';
import type {AuthoringBridge,BridgeConfirmation,BridgeManualMaterialItem,BridgeManualTargetScope,BridgeMaterialDefinitionBasis} from '@/lib/api';
import {bridgeMaterialBasisLabels} from './BridgeMaterialCard';
import {bridgeCanUseDrugLabel,bridgeTargetQuoteLines} from './bridge-model';

function updatedSelection(values: string[], id: string, checked: boolean) {
  return checked ? [...values, id] : values.filter(value => value !== id);
}

type ManualDialogProps<T> = {
  data: AuthoringBridge;
  disabled: boolean;
  onClose: () => void;
  onSubmit: (value: T) => Promise<string | null>;
};

export function BridgeManualTargetDialog({data,disabled,onClose,onSubmit}: ManualDialogProps<BridgeManualTargetScope>) {
  const [sourceId,setSourceId] = useState('');
  const [quote,setQuote] = useState(data.object_requirement.range);
  const [values,setValues] = useState<Record<string,string[]>>({});
  const [category,setCategory] = useState(false);
  const [className,setClassName] = useState('');
  const [allConfirmed,setAllConfirmed] = useState(false);
  const [error,setError] = useState('');
  const options = data.target_manual_options ?? [];
  const source = options.find(option => option.id === sourceId);
  const drugLabel = bridgeCanUseDrugLabel(data,sourceId);
  const authorLines = bridgeTargetQuoteLines(data.object_requirement);
  const fieldValues = Object.fromEntries(Object.entries(values).filter(([,selected]) => selected.length > 0));
  const hasFields = Object.keys(fieldValues).length > 0;
  async function submit() {
    if (disabled || !source) return;
    if (!quote.trim() || !authorLines.some(original => original?.includes(quote))) {
      setError('请从上方要求中逐字复制一段原话，保留写明的条件。');
      return;
    }
    if (category && (!source.classification_supported || hasFields || !className.trim() || !quote.includes(className.trim()))) {
      setError(drugLabel?'请填写原话中已写明的类别名称。按说明书分类核实时，请清除上方所选条件。'
        :'请填写原话中已写明的类别名称。按资料核实类别时，请清除上方所选条件。');
      return;
    }
    if (!hasFields && !category && !allConfirmed) {
      setError('请选择范围条件，或明确确认逐条检查这类记录。');
      return;
    }
    const message = await onSubmit({
      source_id:source.id,
      author_quote:quote,
      field_values:fieldValues,
      ...(category ? {target_class:{class_name:className.trim(),author_quote:quote}} : {}),
    });
    if (message) setError(message);
    else onClose();
  }
  return <Dialog open onOpenChange={open => {if (!open && !disabled) onClose();}}>
    <DialogContent className="b1-light b2-dialog">
      <DialogHeader><DialogTitle>手动选择检查范围</DialogTitle><DialogDescription>对照原话选择这次要逐条检查的记录。</DialogDescription></DialogHeader>
      <div className="b2-dialog-scroll bl-stack">
        <blockquote className="b2-source-quote whitespace-pre-wrap">{authorLines.join('\n')}</blockquote>
        <label className="bl-field"><span>记录类别</span>
          <select disabled={disabled} value={sourceId} onChange={event => {setSourceId(event.target.value);setValues({});setCategory(false);setClassName('');setAllConfirmed(false);setError('');}}>
            <option value="">请选择</option>
            {options.map(option => <option value={option.id} key={option.id}>{option.label}</option>)}
          </select>
        </label>
        <label className="bl-field"><span>对应的范围原话</span><Textarea disabled={disabled} value={quote} maxLength={20000} onChange={event => setQuote(event.target.value)} /></label>
        {source && Object.entries(source.fields).map(([field,option]) => option.known_values.length > 0 && <fieldset disabled={disabled || category} key={field} className="bl-choices">
          <legend>{option.label}</legend>
          {option.known_values.map(name => <label className="bl-check" key={name}>
            <input type="checkbox" checked={values[field]?.includes(name) ?? false} onChange={event => {
              setValues({...values,[field]:updatedSelection(values[field] ?? [],name,event.target.checked)});
              setAllConfirmed(false);
            }} />{name}
          </label>)}
        </fieldset>)}
        {source?.classification_supported && <label className="bl-check">
          <input type="checkbox" disabled={disabled || hasFields} checked={category} onChange={event => {
            setCategory(event.target.checked);
            setAllConfirmed(false);
          }} />{drugLabel?'按说明书分类核实原话中写明的类别':'按资料核实原话中写明的类别'}
        </label>}
        {source && category && <label className="bl-field"><span>原话里的类别名称</span><Input disabled={disabled} value={className} maxLength={300} onChange={event => setClassName(event.target.value)} /></label>}
        {source && !hasFields && !category && <label className="bl-check">
          <input type="checkbox" disabled={disabled} checked={allConfirmed} onChange={event => setAllConfirmed(event.target.checked)} />检查这类记录中的每一条
        </label>}
        {error && <p role="alert" className="b2-required">{error}</p>}
      </div>
      <DialogFooter><Button variant="outline" disabled={disabled} onClick={onClose}>取消</Button><Button disabled={disabled || !source} onClick={() => void submit()}>保存检查范围</Button></DialogFooter>
    </DialogContent>
  </Dialog>;
}

export function BridgeManualMaterialDialog({data,value,disabled,onClose,onSubmit}: ManualDialogProps<BridgeManualMaterialItem> & {value:BridgeConfirmation}) {
  const target = data.target_scope_proposal;
  const withoutReferences = data.material_has_reference_bindings === false;
  const adoptedTarget = target?.status === 'suggested' && value.target.mode === 'author_scope'
    && target.proposal_hash === value.target.scope_proposal_hash && target.source_id === value.target.source_id ? target : undefined;
  const drugLabelTarget = bridgeCanUseDrugLabel(data,adoptedTarget?.source_id);
  const targetClass = (withoutReferences ? drugLabelTarget : !!adoptedTarget) ? adoptedTarget?.target_class : undefined;
  const targetSegments = (data.material_manual_segments ?? []).filter(segment => targetClass
    && ['C2.range','C2.unit','C2.note'].includes(segment.key) && segment.text.includes(targetClass.author_quote));
  const targetQuote = targetClass?.author_quote ?? '';
  const targetSegment = targetSegments.find(segment => segment.text === targetQuote)
    ?? targetSegments.find(segment => segment.text.indexOf(targetQuote) === segment.text.lastIndexOf(targetQuote));
  const targetName = targetClass?.class_name ?? '';
  const targetSources = adoptedTarget?.source_id ? [adoptedTarget.source_id] : [];
  const allAspects = data.aspects.map(aspect => aspect.id);
  const startWithTarget = drugLabelTarget && !!targetClass;
  const [className,setClassName] = useState(startWithTarget ? targetName : '');
  const [authorKey,setAuthorKey] = useState(startWithTarget ? targetSegment?.key ?? '' : '');
  const [quote,setQuote] = useState(startWithTarget ? targetQuote : '');
  const [aspects,setAspects] = useState<string[]>(startWithTarget ? allAspects : []);
  const [sources,setSources] = useState<string[]>(startWithTarget ? targetSources : []);
  const [guidelines,setGuidelines] = useState<string[]>([]);
  const [purpose,setPurpose] = useState(startWithTarget);
  const [referenceBasis,setReferenceBasis] = useState<BridgeMaterialDefinitionBasis>('author_definition');
  const [error,setError] = useState('');
  const basis = purpose ? 'drug_label' : referenceBasis;
  const segments = purpose ? targetSegments : (data.material_manual_segments ?? []).filter(segment => segment.aspect_ids.length > 0);
  const segment = segments.find(option => option.key === authorKey);
  const aspectOptions = data.aspects.filter(aspect => purpose || segment?.aspect_ids.includes(aspect.id));
  const selectedSourceOptions = data.sources.filter(source => source.id === adoptedTarget?.source_id || value.background_source_ids?.includes(source.id));
  const backgroundSources = data.sources.filter(source => value.background_source_ids?.includes(source.id));
  const drugLabelBackgroundSources = backgroundSources.filter(source => bridgeCanUseDrugLabel(data,source.id));
  const lookupSources = (purpose ? selectedSourceOptions.filter(source => source.id === adoptedTarget?.source_id) : backgroundSources)
    .filter(source => data.material_manual_source_ids?.includes(source.id));
  const sourceOptions = !withoutReferences || purpose ? lookupSources
    : basis === 'drug_label' ? drugLabelBackgroundSources : selectedSourceOptions;
  const referenceProposal = data.reference_scope_proposal;
  const referenceChoice = value.reference_scope;
  const entries = referenceChoice && referenceProposal?.proposal_hash === referenceChoice.proposal_hash
    ? referenceProposal.entries.filter(entry => referenceChoice.selected_ids.includes(entry.id)) : [];
  function matchesAspect(entry: typeof entries[number],aspectId: string) {
    return (referenceProposal?.aspect_files?.[aspectId]?.includes(entry.file_id) ?? false)
      && (referenceChoice?.by_aspect?.[aspectId]?.includes(entry.id) ?? !referenceChoice?.by_aspect);
  }
  const guidelineOptions = entries.filter(entry => aspects.some(id => matchesAspect(entry,id)));
  const selectedGuidelines = guidelineOptions.filter(entry => guidelines.includes(entry.id));
  function choosePurpose(next: boolean) {
    setPurpose(next);
    setClassName(next ? targetName : '');
    setAuthorKey(next && withoutReferences ? targetSegment?.key ?? '' : '');
    setQuote(next && withoutReferences ? targetQuote : '');
    setAspects(next && withoutReferences ? allAspects : []);
    setSources(next ? targetSources : []);
    setGuidelines([]);
    setError('');
  }
  function selectSegment(key: string) {
    setAuthorKey(key);
    setQuote(purpose ? targetQuote : segments.find(option => option.key === key)?.text ?? '');
    setAspects(purpose && withoutReferences ? allAspects : []);
    setGuidelines([]);
  }
  async function submit() {
    if (disabled || !segment) return;
    const name = className.trim();
    if (!name || !quote.includes(name) || !segment.text.includes(quote) || segment.text.indexOf(quote) !== segment.text.lastIndexOf(quote)) {
      setError('类别名称要出现在原句中。请逐字引用一段能唯一找到的原句。');
      return;
    }
    const validSources = sources.length > 0 && sources.every(id => sourceOptions.some(source => source.id === id));
    if (withoutReferences) {
      if (!aspects.length) {
        setError('请选择使用此类别的检查方面。');
        return;
      }
      if (!validSources) {
        setError(basis === 'drug_label'?'请选择可以按说明书核实类别的记录。':'请选择使用此类别的记录。');
        return;
      }
    } else if (!aspects.length || !validSources || aspects.some(id => !selectedGuidelines.some(entry => matchesAspect(entry,id)))) {
      setError('请选择使用此类别的检查方面、记录，以及每个方面的资料原文。');
      return;
    }
    const message = await onSubmit({
      kind:'classification',class_name:name,definition_quote:{key:segment.key,quote},
      aspect_ids:aspects,source_ids:sources,guideline_ids:withoutReferences ? [] : selectedGuidelines.map(entry => entry.id),
      ...(withoutReferences ? {definition_basis:basis} : {}),
      ...(purpose ? {purpose:'target'} : {}),
    });
    if (message) setError(message);
    else onClose();
  }
  return <Dialog open onOpenChange={open => {if (!open && !disabled) onClose();}}>
    <DialogContent className="b1-light b2-dialog">
      <DialogHeader><DialogTitle>手动填写类别</DialogTitle><DialogDescription>{withoutReferences
        ?'引用你已经写下的要求，核对类别的识别方式、检查方面和记录。'
        :'引用你已经写下的类别定义，再勾选它用于哪些检查、记录和资料。'}</DialogDescription></DialogHeader>
      <div className="b2-dialog-scroll bl-stack">
        {targetClass && <label className="bl-check">
          <input type="checkbox" disabled={disabled} checked={purpose} onChange={event => choosePurpose(event.target.checked)} />用“{targetClass.class_name}”确定检查哪些记录
        </label>}
        {withoutReferences && purpose && <p className="bl-help-text">按药品说明书分类核实。范围无法确认的记录会单列，请人工核对。</p>}
        {withoutReferences && !purpose && drugLabelBackgroundSources.length > 0 && <fieldset disabled={disabled} className="bl-choices">
          <legend>怎样识别这个类别</legend>
          {(['author_definition','drug_label'] as const).map(option => <label className="bl-check" key={option}>
            <input type="radio" name="bridge-material-basis" checked={basis === option} onChange={() => {
              setReferenceBasis(option);setSources([]);setError('');
            }} />{bridgeMaterialBasisLabels[option]}
          </label>)}
        </fieldset>}
        <label className="bl-field"><span>类别名称</span><Input disabled={disabled} readOnly={purpose} value={className} maxLength={300} onChange={event => setClassName(event.target.value)} /></label>
        <label className="bl-field"><span>类别原话来自哪里</span>
          <select disabled={disabled} value={authorKey} onChange={event => selectSegment(event.target.value)}>
            <option value="">请选择已写好的要求</option>
            {segments.map(option => <option key={option.key} value={option.key}>{option.text.slice(0,100)}{option.text.length > 100 ? '…' : ''}</option>)}
          </select>
        </label>
        {segments.length === 0 && <p className="bl-help-text">这里没有可引用的类别定义。请返回原要求，写清类别定义和适用的检查方面。</p>}
        {segment && <label className="bl-field"><span>类别定义原句</span><Textarea disabled={disabled} readOnly={purpose} value={quote} maxLength={16000} onChange={event => setQuote(event.target.value)} /></label>}
        {segment && <fieldset disabled={disabled || purpose && withoutReferences} className="bl-choices"><legend>用于哪些检查方面</legend>
          {aspectOptions.map(aspect => <label className="bl-check" key={aspect.id}>
            <input type="checkbox" checked={aspects.includes(aspect.id)} onChange={event => {setAspects(updatedSelection(aspects,aspect.id,event.target.checked));setGuidelines([]);}} />{aspect.label}
          </label>)}
        </fieldset>}
        <fieldset disabled={disabled || purpose} className="bl-choices"><legend>使用哪些记录</legend>
          {sourceOptions.map(source => <label className="bl-check" key={source.id}>
            <input type="checkbox" checked={sources.includes(source.id)} onChange={event => setSources(updatedSelection(sources,source.id,event.target.checked))} />{source.label}
          </label>)}
          {sourceOptions.length === 0 && <p className="bl-help-text">{withoutReferences && basis === 'author_definition'
            ?'请先采用检查范围，或在参考记录中选择此类别用到的记录。'
            :'请返回本页的参考记录，选择可用于识别类别的记录。'}</p>}
        </fieldset>
        {!withoutReferences && aspects.length > 0 && <fieldset disabled={disabled} className="bl-choices"><legend>使用哪些资料原文</legend>
          {guidelineOptions.map(entry => <label className="bl-check" key={entry.id}>
            <input type="checkbox" checked={guidelines.includes(entry.id)} onChange={event => setGuidelines(updatedSelection(guidelines,entry.id,event.target.checked))} />
            《{entry.document_name}》 · {entry.title} · 第 {entry.pages.join('、')} 页
          </label>)}
          {aspects.some(id => !guidelineOptions.some(entry => matchesAspect(entry,id))) && <p className="bl-help-text">请返回本页的参考资料范围，为每个所选检查方面勾选原文。</p>}
        </fieldset>}
        {error && <p role="alert" className="b2-required">{error}</p>}
      </div>
      <DialogFooter><Button variant="outline" disabled={disabled} onClick={onClose}>取消</Button><Button disabled={disabled || !segment} onClick={() => void submit()}>保存类别内容</Button></DialogFooter>
    </DialogContent>
  </Dialog>;
}
