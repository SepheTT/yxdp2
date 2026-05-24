"use client";

import { useEffect, useMemo, useState } from "react";
import { Loader2 } from "lucide-react";
import { updateMe } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { roleBadgeVariant } from "@/lib/badge-styles";
import { toast } from "sonner";

const ROLE_LABEL: Record<string, string> = {
  admin: "管理员",
  member: "成员",
  viewer: "访客",
};

interface ProfileFormSectionProps {
  /** Initial values; the form is uncontrolled internally but seeded from these. */
  initialDisplayName: string;
  initialEmail: string;
  /** Read-only context shown in the form. */
  username: string;
  role: string;
  /** Called after a successful save. `result.user_id` is forwarded so the
   *  parent MUST guard its local snapshot update against stale writes:
   *    setProfile((prev) =>
   *      prev && prev.user_id === result.user_id ? { ...prev, ... } : prev,
   *    );
   */
  onSuccess?: (result: {
    user_id: string;
    display_name: string | null;
    email: string | null;
  }) => void;
}

export function ProfileFormSection({
  initialDisplayName,
  initialEmail,
  username,
  role,
  onSuccess,
}: ProfileFormSectionProps): JSX.Element {
  const { updateUserProfile, refreshMe } = useAuth();
  const [displayName, setDisplayName] = useState(initialDisplayName);
  const [email, setEmail] = useState(initialEmail);
  const [saving, setSaving] = useState(false);

  // If parent passes new initial values (e.g., dialog re-opened with fresh getMe data),
  // resync. Compare against original initial values, not current edits.
  useEffect(() => {
    setDisplayName(initialDisplayName);
  }, [initialDisplayName]);
  useEffect(() => {
    setEmail(initialEmail);
  }, [initialEmail]);

  const dirty = useMemo(
    () => displayName !== initialDisplayName || email !== initialEmail,
    [displayName, email, initialDisplayName, initialEmail],
  );

  async function handleSubmit(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    setSaving(true);
    try {
      // Note: empty string → undefined → backend skips that field. This means
      // users cannot clear an existing email/display_name; only change it to
      // a new non-empty value. Pre-existing limitation, declared in spec §2.
      const result = await updateMe({
        display_name: displayName || undefined,
        email: email || undefined,
      });
      toast.success("个人信息已更新");
      // 1) Synchronously patch the global AuthContext with the server's
      //    response. We pass result.user_id so updateUserProfile can drop
      //    the patch if the user logged out / switched accounts while the
      //    PATCH was in flight — see auth-context.tsx expectedUserId guard.
      //    This is what makes "顶栏立即同步刷新" a hard guarantee:
      //    setUser is sync, no network round-trip, so the header/sidebar
      //    username updates the moment this line runs.
      updateUserProfile(result.user_id, { display_name: result.display_name });
      // 2) Notify parent immediately so its local snapshot reflects the new
      //    values (email lives outside AuthUser; parent owns the snapshot).
      onSuccess?.({
        user_id: result.user_id,
        display_name: result.display_name,
        email: result.email,
      });
      // 3) Best-effort calibration: re-fetch /auth/me in the background. We
      //    do NOT await this — a slow /auth/me would otherwise keep the save
      //    button stuck on "saving" even though the PATCH already succeeded.
      //    refreshMe internally swallows errors and no-ops on failure; even
      //    if it never finishes, step 1 already synced the visible username.
      void refreshMe();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      <div className="grid gap-4 md:grid-cols-2">
        <div className="space-y-2">
          <Label htmlFor="profile-section-username">用户名</Label>
          <Input
            id="profile-section-username"
            value={username}
            disabled
            className="bg-secondary"
          />
        </div>

        <div className="space-y-2">
          <Label>角色</Label>
          <div className="flex h-10 items-center rounded-md border border-border bg-secondary px-3">
            <Badge variant={roleBadgeVariant(role)}>
              {ROLE_LABEL[role] ?? role}
            </Badge>
          </div>
        </div>

        <div className="space-y-2">
          <Label htmlFor="profile-section-display-name">显示名</Label>
          <Input
            id="profile-section-display-name"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            placeholder="你的显示名称"
          />
        </div>

        <div className="space-y-2">
          <Label htmlFor="profile-section-email">邮箱</Label>
          <Input
            id="profile-section-email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="your@email.com"
          />
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border-faint pt-4">
        <p className="text-sm leading-6 text-muted-foreground">
          只会更新当前用户的显示名和邮箱，不影响权限、部门或用户名。
        </p>
        <Button type="submit" disabled={saving || !dirty}>
          {saving ? <Loader2 className="size-4 animate-spin" /> : null}
          保存修改
        </Button>
      </div>
    </form>
  );
}
