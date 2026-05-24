"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Loader2 } from "lucide-react";
import { getMe, type MeProfile } from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ProfileFormSection } from "./ProfileFormSection";
import { PasswordFormSection } from "./PasswordFormSection";

interface AccountDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function AccountDialog({ open, onOpenChange }: AccountDialogProps): JSX.Element {
  const [profile, setProfile] = useState<MeProfile | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const loadProfile = useCallback(async (): Promise<void> => {
    setLoading(true);
    setLoadError(null);
    try {
      const data = await getMe();
      setProfile(data);
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : "加载个人信息失败");
    } finally {
      setLoading(false);
    }
  }, []);

  // Pull a fresh /auth/me each time the dialog opens. This is the only way to
  // get the user's email (useAuth().user does not carry email).
  useEffect(() => {
    if (!open) {
      return;
    }
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    getMe()
      .then((data) => {
        if (!cancelled) setProfile(data);
      })
      .catch((error) => {
        if (!cancelled) {
          setLoadError(error instanceof Error ? error.message : "加载个人信息失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[640px]">
        <DialogHeader>
          <DialogTitle>账户设置</DialogTitle>
          <DialogDescription>更新个人信息或修改登录密码</DialogDescription>
        </DialogHeader>

        {loading ? (
          <div className="flex items-center justify-center py-12">
            <Loader2 className="size-6 animate-spin text-muted-foreground" />
          </div>
        ) : loadError ? (
          <div className="flex flex-col items-center justify-center gap-3 py-12 text-center">
            <AlertTriangle className="size-6 text-destructive" />
            <div className="space-y-1">
              <p className="text-sm font-medium text-foreground">无法加载个人信息</p>
              <p className="text-xs text-muted-foreground">{loadError}</p>
            </div>
            <Button variant="outline" size="sm" onClick={() => void loadProfile()}>
              重试
            </Button>
          </div>
        ) : !profile ? null : (
          <Tabs defaultValue="profile" className="w-full">
            <TabsList className="grid w-full grid-cols-2">
              <TabsTrigger value="profile">个人信息</TabsTrigger>
              <TabsTrigger value="security">安全</TabsTrigger>
            </TabsList>

            <TabsContent value="profile" className="mt-4">
              <ProfileFormSection
                initialDisplayName={profile.display_name ?? ""}
                initialEmail={profile.email ?? ""}
                username={profile.username}
                role={profile.role}
                onSuccess={(result) => {
                  // Same expectedUserId guard as AuthContext.updateUserProfile:
                  // if the dialog's local profile snapshot has rotated to a
                  // different user_id (e.g., parent re-fetched a new identity
                  // while a slow PATCH was in flight), drop the stale write.
                  setProfile((prev) =>
                    prev && prev.user_id === result.user_id
                      ? { ...prev, display_name: result.display_name, email: result.email }
                      : prev,
                  );
                }}
              />
            </TabsContent>

            <TabsContent value="security" className="mt-4">
              <PasswordFormSection showAlert={false} />
            </TabsContent>
          </Tabs>
        )}
      </DialogContent>
    </Dialog>
  );
}
