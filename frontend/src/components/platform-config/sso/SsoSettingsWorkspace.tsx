"use client";

/**
 * LOCAL（非上游）：管理中心 › 单点登录。
 *
 * 一张表单、9 项，全部中文大白话；**统一登录的全部配置都在这里**
 * （后端存在数据库里，不读任何环境变量）。密钥加密保存、永不回显。
 */
import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Copy, Loader2, PlugZap, ShieldAlert, XCircle } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import {
  ApiRequestError,
  getSsoSettings,
  testSsoConnection,
  updateSsoSettings,
  type SsoConnectionTest,
  type SsoSettingsView,
} from "@/lib/api";

const MISSING_LABELS: Record<string, string> = {
  app_base_url: "本系统对外访问地址",
  issuer: "统一登录服务地址",
  client_id: "客户端编号",
  client_secret: "客户端密钥",
};

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-2">
      <Label className="text-[13px] font-semibold text-[#10244A]">{label}</Label>
      {children}
      {hint ? <p className="text-[12px] leading-relaxed text-[#7B8EAB]">{hint}</p> : null}
    </div>
  );
}

function Card({ title, description, children }: { title: string; description?: string; children: React.ReactNode }) {
  return (
    <section className="rounded-lg border border-[#DCE6F3] bg-white p-6 shadow-[0_2px_10px_rgba(35,67,108,0.05)]">
      <h2 className="text-[15px] font-semibold text-[#10244A]">{title}</h2>
      {description ? <p className="mt-1 text-[12px] text-[#7B8EAB]">{description}</p> : null}
      <div className="mt-5 space-y-5">{children}</div>
    </section>
  );
}

export default function SsoSettingsWorkspace() {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [view, setView] = useState<SsoSettingsView | null>(null);
  const [test, setTest] = useState<SsoConnectionTest | null>(null);

  const [enabled, setEnabled] = useState(false);
  const [appBaseUrl, setAppBaseUrl] = useState("");
  const [issuer, setIssuer] = useState("");
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [postLogoutUri, setPostLogoutUri] = useState("");
  const [jitEnabled, setJitEnabled] = useState(true);
  const [jitRole, setJitRole] = useState("viewer");
  const [allowLocalAdmin, setAllowLocalAdmin] = useState(true);

  const applyView = useCallback((data: SsoSettingsView) => {
    setView(data);
    setEnabled(data.enabled);
    setAppBaseUrl(data.app_base_url);
    setIssuer(data.issuer);
    setClientId(data.client_id);
    setClientSecret("");
    setPostLogoutUri(data.post_logout_redirect_uri || "");
    setJitEnabled(data.jit_enabled);
    setJitRole(data.jit_default_role || "viewer");
    setAllowLocalAdmin(data.allow_local_admin);
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const data = await getSsoSettings();
        if (!cancelled) applyView(data);
      } catch (error) {
        if (!cancelled) toast.error(error instanceof Error ? error.message : "加载单点登录配置失败");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [applyView]);

  async function handleTest() {
    setTesting(true);
    setTest(null);
    try {
      setTest(await testSsoConnection(issuer));
    } catch (error) {
      setTest({ ok: false, message: error instanceof Error ? error.message : "测试失败" });
    } finally {
      setTesting(false);
    }
  }

  async function handleSave() {
    if (!view) return;
    setSaving(true);
    try {
      const data = await updateSsoSettings({
        enabled,
        app_base_url: appBaseUrl,
        issuer,
        client_id: clientId,
        ...(clientSecret ? { client_secret: clientSecret } : {}),
        post_logout_redirect_uri: postLogoutUri.trim(),
        jit_enabled: jitEnabled,
        jit_default_role: jitRole,
        allow_local_admin: allowLocalAdmin,
        version: view.version,
      });
      applyView(data);
      toast.success(enabled ? "已保存，统一登录已开启" : "已保存，统一登录已关闭");
    } catch (error) {
      toast.error(
        error instanceof ApiRequestError || error instanceof Error
          ? error.message
          : "保存失败",
      );
    } finally {
      setSaving(false);
    }
  }

  async function copy(value: string, label: string) {
    try {
      await navigator.clipboard.writeText(value);
      toast.success(`${label}已复制`);
    } catch {
      toast.error("复制失败，请手动选择复制");
    }
  }

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-16 text-sm text-[#526681]">
        <Loader2 className="size-4 animate-spin" aria-hidden="true" />
        正在加载单点登录配置…
      </div>
    );
  }

  const missing = (view?.missing_fields ?? []).map((key) => MISSING_LABELS[key] ?? key);

  return (
    <div className="mx-auto w-full max-w-[880px] space-y-6 pb-16">
      <Card title="总开关" description="关闭时使用本系统的账号密码登录；开启后未登录的用户会被带到统一登录页。">
        <div className="flex items-center justify-between gap-6">
          <div>
            <p className="text-[14px] font-semibold text-[#10244A]">启用统一登录</p>
            <p className="mt-1 text-[12px] text-[#7B8EAB]">
              {enabled ? "当前：全站走统一登录（管理员应急入口仍可用 /login?local=1）" : "当前：本系统账号密码登录"}
            </p>
          </div>
          <Switch checked={enabled} onCheckedChange={setEnabled} aria-label="启用统一登录" />
        </div>
        {enabled && missing.length > 0 ? (
          <p className="flex items-start gap-2 rounded-md border border-[#F0D9A8] bg-[#FEF7E6] px-3 py-2 text-[12px] text-[#8A5B00]">
            <ShieldAlert className="mt-[1px] size-4 shrink-0" aria-hidden="true" />
            开启前还差：{missing.join("、")}
          </p>
        ) : null}
      </Card>

      <Card title="统一登录服务" description="医院统一登录（SSO）的服务地址，形如 http://10.20.30.40:8180/realms/hospital-demo">
        <Field
          label="统一登录服务地址"
          hint="只填到 realm 为止；各接口地址由系统自动获取，不要手工拼路径。"
        >
          <div className="flex flex-col gap-3 sm:flex-row">
            <Input
              value={issuer}
              onChange={(event) => setIssuer(event.target.value)}
              placeholder="http://10.20.30.40:8180/realms/hospital-demo"
              className="h-11"
            />
            <Button
              type="button"
              variant="outline"
              onClick={() => void handleTest()}
              disabled={testing || !issuer.trim()}
              className="h-11 shrink-0"
            >
              {testing ? <Loader2 className="mr-2 size-4 animate-spin" /> : <PlugZap className="mr-2 size-4" />}
              测试连接
            </Button>
          </div>
        </Field>
        {test ? (
          <p
            className={`flex items-start gap-2 rounded-md px-3 py-2 text-[12px] ${
              test.ok
                ? "border border-[#C7E6D8] bg-[#F1FAF6] text-[#0F6B4A]"
                : "border border-[#F3C7C7] bg-[#FDF3F3] text-[#9B2C2C]"
            }`}
            role="status"
          >
            {test.ok ? (
              <CheckCircle2 className="mt-[1px] size-4 shrink-0" aria-hidden="true" />
            ) : (
              <XCircle className="mt-[1px] size-4 shrink-0" aria-hidden="true" />
            )}
            <span>
              {test.message}
              {test.ok && test.issuer ? `（issuer：${test.issuer}）` : null}
            </span>
          </p>
        ) : null}
      </Card>

      <Card title="本系统在统一登录里的身份" description="这几项由统一登录那边分配；回调地址要发给对方登记，否则登录会被拒绝。">
        <Field label="本系统对外访问地址" hint="用于生成下面的回调地址；填浏览器实际访问本系统的地址（含端口）。">
          <Input
            value={appBaseUrl}
            onChange={(event) => setAppBaseUrl(event.target.value)}
            placeholder="http://10.20.30.40:3000"
            className="h-11"
          />
        </Field>

        <Field label="客户端编号">
          <Input
            value={clientId}
            onChange={(event) => setClientId(event.target.value)}
            placeholder="yxdp2-hospital"
            className="h-11"
          />
        </Field>

        <Field
          label="客户端密钥"
          hint={
            view?.client_secret_configured
              ? "已配置（出于安全不回显）。留空表示不修改；要更换就直接填新的。"
              : "由统一登录那边通过离线/私聊渠道给你，保存后加密存储、不再显示。"
          }
        >
          <Input
            type="password"
            value={clientSecret}
            onChange={(event) => setClientSecret(event.target.value)}
            placeholder={view?.client_secret_configured ? "已配置（留空不改）" : "请填写客户端密钥"}
            autoComplete="new-password"
            className="h-11"
          />
        </Field>

        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="回调地址（只读）">
            <div className="flex gap-2">
              <Input readOnly value={view?.redirect_uri ?? ""} className="h-11 bg-[#F7FAFE]" />
              <Button
                type="button"
                variant="outline"
                className="h-11 shrink-0"
                onClick={() => void copy(view?.redirect_uri ?? "", "回调地址")}
                disabled={!view?.redirect_uri}
              >
                <Copy className="size-4" />
              </Button>
            </div>
          </Field>
          <Field
            label="登出后回到"
            hint="留空 = 本系统登录页（<对外地址>/login）。若统一登录要求登出后回他们的工作台，就填那个地址（含末尾斜杠，必须与他们登记的逐字一致）。"
          >
            <Input
              value={postLogoutUri}
              onChange={(event) => setPostLogoutUri(event.target.value)}
              placeholder={view?.app_base_url ? `${view.app_base_url}/login` : "http://…/login"}
              className="h-11"
            />
          </Field>
        </div>
      </Card>

      <Card title="登录行为">
        <Field label="首次见到统一登录来的新用户">
          <Select value={jitEnabled ? "jit" : "deny"} onValueChange={(value) => setJitEnabled(value === "jit")}>
            <SelectTrigger className="h-11">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="deny">不允许进入（必须在统一登录里开好账号）</SelectItem>
              <SelectItem value="jit">自动建账号（给最小权限）</SelectItem>
            </SelectContent>
          </Select>
        </Field>

        {jitEnabled ? (
          <Field label="自动建账号的默认角色" hint="只影响新建的影子账号；上游改了账号（sub 变化）时会自动把绑定更新到新身份，复用本系统已有账号。">
            <Select value={jitRole} onValueChange={setJitRole}>
              <SelectTrigger className="h-11">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="viewer">查看者（最小权限）</SelectItem>
                <SelectItem value="member">成员</SelectItem>
              </SelectContent>
            </Select>
          </Field>
        ) : null}

        <div className="flex items-center justify-between gap-6">
          <div>
            <p className="text-[14px] font-semibold text-[#10244A]">管理员兜底登录</p>
            <p className="mt-1 text-[12px] text-[#7B8EAB]">
              允许统一登录不可用时，管理员从隐藏入口（/login?local=1）用本系统账号登录
            </p>
          </div>
          <Switch checked={allowLocalAdmin} onCheckedChange={setAllowLocalAdmin} aria-label="允许管理员兜底登录" />
        </div>
      </Card>

      <div className="flex items-center justify-between gap-4">
        <p className="text-[12px] text-[#7B8EAB]">
          {view?.updated_at
            ? `上次保存：${view.updated_at}${view.updated_by ? ` · 由 ${view.updated_by}` : ""}`
            : "尚未保存过配置"}
        </p>
        <Button
          type="button"
          onClick={() => void handleSave()}
          disabled={saving}
          className="h-11 min-w-[132px] rounded-sm bg-[#1B5FE0] hover:bg-[#1550C4]"
        >
          {saving ? <Loader2 className="mr-2 size-4 animate-spin" /> : null}
          {saving ? "保存中…" : "保存"}
        </Button>
      </div>
      <p className="text-[12px] text-[#7B8EAB]">
        保存后立即生效：新的登录跳统一登录，已经在线的用户不受影响。
      </p>
    </div>
  );
}
