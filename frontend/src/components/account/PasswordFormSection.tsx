"use client";

import { useEffect, useMemo, useState } from "react";
import { Loader2, ShieldCheck } from "lucide-react";
import { changePassword, getSsoStatus } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { toast } from "sonner";

type PasswordStatus =
  | { variant: "secondary"; text: "至少 6 个字符" }
  | { variant: "warning"; text: "长度不足" }
  | { variant: "danger"; text: "两次输入不一致" }
  | { variant: "success"; text: "可提交修改" }
  | { variant: "info"; text: "继续填写确认密码" };

interface PasswordFormSectionProps {
  /** Whether to render the surrounding informational <Alert/>. Settings page passes true; dialog passes false. */
  showAlert?: boolean;
  /** Called after a successful password change. Useful for the parent to clear other UI or close a dialog. */
  onSuccess?: () => void;
}

export function PasswordFormSection({
  showAlert = false,
  onSuccess,
}: PasswordFormSectionProps): JSX.Element {
  const { user } = useAuth();
  // 统一登录开启时：业务用户的口令由统一登录管理，本组件不再对外提供修改入口；
  // 仅管理员保留，用于轮换「统一登录不可用时的本地应急口令」（规格 §11.2）。
  const [ssoEnabled, setSsoEnabled] = useState(false);
  const [ssoChecked, setSsoChecked] = useState(false);
  const [oldPassword, setOldPassword] = useState("");
  const [newPwd, setNewPwd] = useState("");
  const [confirmPwd, setConfirmPwd] = useState("");
  const [changingPwd, setChangingPwd] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void getSsoStatus()
      .then((status) => {
        if (!cancelled) setSsoEnabled(Boolean(status?.enabled));
      })
      .catch(() => {
        if (!cancelled) setSsoEnabled(false);
      })
      .finally(() => {
        if (!cancelled) setSsoChecked(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const isAdmin = (user?.role ?? "") === "admin";
  const hideForSso = ssoChecked && ssoEnabled && !isAdmin;

  const passwordStatus = useMemo<PasswordStatus>(() => {
    if (!newPwd && !confirmPwd) {
      return { variant: "secondary", text: "至少 6 个字符" };
    }
    if (newPwd.length < 6) {
      return { variant: "warning", text: "长度不足" };
    }
    if (confirmPwd && newPwd !== confirmPwd) {
      return { variant: "danger", text: "两次输入不一致" };
    }
    if (newPwd && confirmPwd && newPwd === confirmPwd) {
      return { variant: "success", text: "可提交修改" };
    }
    return { variant: "info", text: "继续填写确认密码" };
  }, [confirmPwd, newPwd]);

  const passwordReady =
    oldPassword.trim().length > 0 && passwordStatus.variant === "success";

  async function handleSubmit(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (newPwd.length < 6) {
      toast.error("新密码至少 6 个字符");
      return;
    }
    if (newPwd !== confirmPwd) {
      toast.error("两次输入的密码不一致");
      return;
    }
    setChangingPwd(true);
    try {
      await changePassword(oldPassword, newPwd);
      toast.success("密码已修改");
      setOldPassword("");
      setNewPwd("");
      setConfirmPwd("");
      onSuccess?.();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "修改密码失败");
    } finally {
      setChangingPwd(false);
    }
  }

  return (
    <div className="space-y-5">
      {hideForSso ? (
        <Alert>
          <ShieldCheck className="h-4 w-4" />
          <AlertTitle>口令由统一登录管理</AlertTitle>
          <AlertDescription>
            本系统已启用统一登录，账号口令统一在统一登录侧修改，本系统不再提供口令修改入口。
          </AlertDescription>
        </Alert>
      ) : null}

      {!hideForSso && ssoChecked && ssoEnabled && isAdmin ? (
        <Alert>
          <ShieldCheck className="h-4 w-4" />
          <AlertTitle>这是本地应急口令，不是统一登录口令</AlertTitle>
          <AlertDescription>
            统一登录已启用，此处修改的口令只用于统一登录不可用时的本地应急入口，建议定期轮换。
          </AlertDescription>
        </Alert>
      ) : null}

      {hideForSso ? null : (
      <>
      {showAlert ? (
        <Alert>
          <ShieldCheck className="h-4 w-4" />
          <AlertTitle>密码修改不会影响当前资料设置</AlertTitle>
          <AlertDescription>
            继续沿用现有密码修改接口；前端只增加填写反馈和布局优化，不调整校验规则。
          </AlertDescription>
        </Alert>
      ) : null}

      <form onSubmit={handleSubmit} className="space-y-5">
        <div className="grid gap-4 md:grid-cols-3">
          <div className="space-y-2">
            <Label htmlFor="pwd-section-old">当前密码</Label>
            <Input
              id="pwd-section-old"
              type="password"
              value={oldPassword}
              onChange={(e) => setOldPassword(e.target.value)}
              placeholder="输入当前密码"
              required
              autoComplete="current-password"
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="pwd-section-new">新密码</Label>
            <Input
              id="pwd-section-new"
              type="password"
              value={newPwd}
              onChange={(e) => setNewPwd(e.target.value)}
              placeholder="至少 6 个字符"
              required
              minLength={6}
              autoComplete="new-password"
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="pwd-section-confirm">确认新密码</Label>
            <Input
              id="pwd-section-confirm"
              type="password"
              value={confirmPwd}
              onChange={(e) => setConfirmPwd(e.target.value)}
              placeholder="再次输入新密码"
              required
              minLength={6}
              autoComplete="new-password"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-faint pt-4">
          <Badge variant={passwordStatus.variant}>{passwordStatus.text}</Badge>
          <Button type="submit" disabled={changingPwd || !passwordReady}>
            {changingPwd ? <Loader2 className="size-4 animate-spin" /> : null}
            修改密码
          </Button>
        </div>
      </form>
      </>
      )}
    </div>
  );
}
