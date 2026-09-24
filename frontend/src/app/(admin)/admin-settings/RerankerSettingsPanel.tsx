"use client";

import { useEffect, useState } from "react";
import { getRerankerSettings, updateRerankerSettings, testRerankerSettings, type RerankerSettings } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export function RerankerSettingsPanel() {
  const [value, setValue] = useState<RerankerSettings | null>(null);
  const [key, setKey] = useState("");
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  async function load() {
    setBusy(true);
    try { setValue(await getRerankerSettings()); setDirty(false); setKey(""); }
    catch { setMessage("无法读取配置，请稍后刷新。"); }
    finally { setBusy(false); }
  }
  useEffect(() => { void load(); }, []);
  function change(patch: Partial<RerankerSettings>) { setValue(v => v ? {...v, ...patch} : v); setDirty(true); setMessage(""); }
  async function save() {
    if (!value) return;
    setBusy(true);
    try {
      const {backend, api_base, model_name, timeout_seconds, version} = value;
      setValue(await updateRerankerSettings({backend, api_base, model_name, timeout_seconds, version, ...(key ? {api_key: key} : {})}));
      setKey(""); setDirty(false); setMessage("已保存，后续检索使用新配置。正在进行的评分保持原配置。");
    } catch (e) { setMessage(e instanceof Error ? e.message : "保存失败"); }
    finally { setBusy(false); }
  }
  async function test() {
    setBusy(true); setMessage("正在测试已保存配置…");
    try { const r = await testRerankerSettings(); setMessage(r.ok ? `连接测试通过，用时 ${r.elapsed_ms} 毫秒。此结果不代表问答质量。` : `测试未通过：${r.reason || "未获得有效分数"}`); }
    catch { setMessage("测试失败，请检查地址、密钥及服务状态。"); }
    finally { setBusy(false); }
  }
  return <section className="rounded-xl border bg-card p-6 space-y-5">
    <div><h2 className="text-lg font-semibold">检索重排</h2><p className="text-sm text-muted-foreground">选择运行模型的位置。设置由后端与 worker 共用，保存不触发模型调用。</p></div>
    {!value ? <Button disabled={busy} onClick={load}>重新读取配置</Button> : <>
      {!value.enabled && <p role="status">部署环境尚未启用重排；保存配置不会自动打开部署开关。</p>}
      <fieldset disabled={busy} className="space-y-4">
        <legend className="font-medium mb-2">调用方式</legend>
        <label className="flex gap-2"><input type="radio" name="reranker-backend" checked={value.backend === "local"} onChange={() => change({backend: "local"})}/>本地模型（当前服务器）</label>
        <label className="flex gap-2"><input type="radio" name="reranker-backend" checked={value.backend === "remote"} onChange={() => change({backend: "remote"})}/>远程接口（公网或院内服务）</label>
        {value.backend === "local" ? <p className="text-sm text-muted-foreground">部署模型：{value.local_model_name}。使用当前服务器可用的计算设备，不是浏览器所在电脑。</p> : <div className="space-y-3 max-w-xl">
          <label className="block">接口地址<Input value={value.api_base} placeholder="https://aiapi.chocwell.com/v1" onChange={e => change({api_base: e.target.value})}/></label>
          <p className="text-sm text-muted-foreground">须支持 HTTPS 的 /rerank 接口。所检索的候选文本将发送到此地址；不会自动切换到其他服务。</p>
          <label className="block">模型名称<Input value={value.model_name} onChange={e => change({model_name: e.target.value})}/></label>
          <label className="block">API 密钥<Input type="password" autoComplete="new-password" value={key} placeholder={value.key_configured ? "已保存；留空保留，更换地址需重新填写" : "填写密钥"} onChange={e => {setKey(e.target.value); setDirty(true);}}/></label>
          <label className="block">接口超时（秒）<Input type="number" min={0.1} max={120} step={0.1} value={value.timeout_seconds} onChange={e => change({timeout_seconds: Number(e.target.value)})}/></label>
          <p className="text-sm text-muted-foreground">仍受检索剩余时限约束；设置更大数值不会延长整轮问答截止。</p>
        </div>}
      </fieldset>
      <div className="flex gap-3"><Button disabled={busy || !dirty} onClick={save}>保存配置</Button><Button variant="outline" disabled={busy || dirty || !value.enabled} onClick={test}>测试已保存配置</Button><Button variant="ghost" disabled={busy} onClick={load}>刷新</Button></div>
      <p className="text-xs text-muted-foreground">连接测试会执行一次不含用户资料的重排请求。不会生成问答。</p>
    </>}
    {message && <p role="status" className="text-sm">{message}</p>}
  </section>;
}
