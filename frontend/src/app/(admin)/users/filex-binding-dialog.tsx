"use client";

import { useRef, useState, type FormEvent } from 'react';
import { confirm } from "@/components/ui/confirm";
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { ApiRequestError, type UserItem } from '@/lib/api';
import {
  removeUserFilexBinding,
  setUserFilexBinding,
  type FilexBindingPayload,
  type HospitalUserFields,
} from '@/lib/hospital-api';

type BindingUser = Pick<UserItem, 'user_id' | 'username'> & HospitalUserFields;

const configurationErrors = new Set([
  '请将当前 SaaS 页面来源加入 CORS_ALLOW_ORIGINS',
  '当前 SaaS 页面来源格式无效',
  'xFile 服务地址配置无效',
  '请配置 xFile 服务地址',
  '请配置持久化凭据加密密钥',
]);

export function FilexBindingDialog({
  user,
  onClose,
  onSaved,
}: {
  user: BindingUser;
  onClose: () => void;
  onSaved: (userId: string, bound: boolean) => void;
}) {
  const busy = useRef(false);
  const [pending, setPending] = useState<'save' | 'remove' | null>(null);
  const [error, setError] = useState('');
  const bound = user.has_filex_binding;

  async function updateBinding(payload?: FilexBindingPayload): Promise<void> {
    if (busy.current) return;
    busy.current = true;
    setPending(payload ? 'save' : 'remove');
    setError('');
    try {
      const result = await (payload
        ? setUserFilexBinding(user.user_id, payload)
        : removeUserFilexBinding(user.user_id));
      onSaved(user.user_id, result.has_filex_binding);
      toast.success(
        result.has_filex_binding
          ? '文档管理 Token 已保存'
          : '文档管理 Token 已解除绑定',
      );
      onClose();
    } catch (requestError) {
      const status =
        requestError instanceof ApiRequestError
          ? requestError.status
          : undefined;
      if (payload && (status === 400 || status === 422)) {
        setError('请核对 xFile 个人 Token 及其读取权限。');
      } else if (
        payload &&
        requestError instanceof ApiRequestError &&
        status === 503 &&
        requestError.detail &&
        configurationErrors.has(requestError.detail)
      ) {
        setError(requestError.detail);
      } else {
        setError(
          payload ? '暂时无法保存绑定，请重试。' : '暂时无法解除绑定，请重试。',
        );
      }
    } finally {
      busy.current = false;
      setPending(null);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    if (busy.current) return;
    const token = new FormData(event.currentTarget).get('token');
    if (typeof token !== 'string' || !token.trim()) {
      setError('请输入 xFile 个人 Token。');
      return;
    }
    void updateBinding({ token });
  }

  function close(): void {
    if (!busy.current) onClose();
  }

  async function removeBinding(): Promise<void> {
    if (
      busy.current ||
      !(await confirm(
        `解除后，${user.username} 将无法使用文档管理。确认解除绑定？`,
      ))
    )
      return;
    void updateBinding();
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <DialogContent showCloseButton={pending === null}>
        <DialogHeader>
          <DialogTitle>文档管理 Token</DialogTitle>
          <DialogDescription>
            {user.username} · {bound ? '已绑定' : '未绑定'}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="filex-token">
              {bound ? '新的个人 Token' : '个人 Token'}
            </Label>
            <Input
              id="filex-token"
              name="token"
              type="password"
              autoComplete="new-password"
              spellCheck={false}
              required
              maxLength={4096}
              readOnly={pending !== null}
            />
          </div>
          {error ? (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          ) : null}
          <DialogFooter>
            {bound ? (
              <Button
                type="button"
                variant="destructive"
                className="sm:mr-auto"
                onClick={removeBinding}
                disabled={pending !== null}
              >
                {pending === 'remove' ? (
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                ) : null}
                解除绑定
              </Button>
            ) : null}
            <Button
              type="button"
              variant="outline"
              onClick={close}
              disabled={pending !== null}
            >
              取消
            </Button>
            <Button type="submit" disabled={pending !== null}>
              {pending === 'save' ? (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              ) : null}
              {bound ? '替换 Token' : '绑定 Token'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
