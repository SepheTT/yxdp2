"use client";

import { useMemo, useState } from "react";
import { Loader2, ShieldCheck } from "lucide-react";
import { changePassword } from "@/lib/api";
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
  const [oldPassword, setOldPassword] = useState("");
  const [newPwd, setNewPwd] = useState("");
  const [confirmPwd, setConfirmPwd] = useState("");
  const [changingPwd, setChangingPwd] = useState(false);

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
    oldPassword.trim().length > 0 &&
    newPwd.length >= 6 &&
    confirmPwd.length >= 6 &&
    newPwd === confirmPwd;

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

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border-faint pt-4">
          <Badge variant={passwordStatus.variant}>{passwordStatus.text}</Badge>
          <Button type="submit" disabled={changingPwd || !passwordReady}>
            {changingPwd ? <Loader2 className="size-4 animate-spin" /> : null}
            修改密码
          </Button>
        </div>
      </form>
    </div>
  );
}
