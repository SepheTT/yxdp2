"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { getFeatureFlagsResult, listPatientRecordEncounterVersions } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { newPatientRecordChat } from "@/lib/patient-record-chat";
import { EMPTY_HIS_MESSAGE, patientRecordError, patientRecordHasEmptySource } from "@/lib/patient-records";
import { canAccessProductCapability, getProductCapability, type ProductRole } from "@/lib/product-capabilities";

// Only mount with records returned by the existing owner-scoped record APIs.
// The binding endpoint rechecks ACL, version membership and readable material.
export function RecordAskEntry({ encounterId, versionId, unavailableReason, showUnavailableReason = true, disabled = false }: {
  encounterId?: string | null;
  versionId?: string | null;
  unavailableReason?: string;
  showUnavailableReason?: boolean;
  disabled?: boolean;
}) {
  const { user } = useAuth();
  const router = useRouter();
  const [flags, setFlags] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const locked = useRef(false);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    void getFeatureFlagsResult().then(result => {
      if (live.current) setFlags(Object.fromEntries(Object.entries(result.flags)
        .filter((entry): entry is [string, boolean] => typeof entry[1] === "boolean")));
    }).catch(() => { if (live.current) setFlags({}); });
    return () => { live.current = false; };
  }, []);
  const context = user ? { role: user.role as ProductRole, accessProfile: user.access_profile, featureFlags: flags } : null;
  const recordCapability = getProductCapability("patient_records.list");
  const chatCapability = getProductCapability("agents.chat");
  if (!context || !recordCapability || !chatCapability ||
    !canAccessProductCapability(recordCapability, context) || !canAccessProductCapability(chatCapability, context)) return null;

  const reason = unavailableReason || (!encounterId ? "请先确认病历身份，再提问。"
    : !versionId ? "病历还没有可读取的内容，处理完成后请刷新再提问。" : "");
  async function ask() {
    if (locked.current || disabled || reason || !encounterId || !versionId) return;
    locked.current = true; setBusy(true); setError("");
    try {
      // Recheck before creating a session, so a known stale/voided/unreadable
      // record does not create an empty chat. Binding remains authoritative.
      const versions = await listPatientRecordEncounterVersions(encounterId);
      if (!live.current) return;
      const version = versions.items.find(item => item.version_id === versionId);
      if (!version) {
        setError("病历版本已变化，请返回列表刷新后再提问。"); return;
      }
      if (version.status !== "active") {
        setError("这个版本已作废，请恢复后再提问。"); return;
      }
      if (version.is_readable !== true) {
        setError(patientRecordHasEmptySource(version)
          ? EMPTY_HIS_MESSAGE : "病历还没有可读取的内容，处理完成后请刷新再提问。"); return;
      }
      const sessionId = await newPatientRecordChat(encounterId, versionId);
      if (live.current) router.push(`/chat/${encodeURIComponent(sessionId)}`);
    } catch (failure) {
      if (live.current) setError(patientRecordError(failure));
    } finally {
      locked.current = false;
      if (live.current) setBusy(false);
    }
  }
  return <div className="max-w-sm space-y-1">
    <Button variant="outline" size="sm" disabled={busy || disabled || Boolean(reason)} onClick={() => void ask()}>
      {busy ? "正在打开对话…" : "就这份病历提问"}
    </Button>
    {reason && showUnavailableReason ? <p className="text-xs text-muted-foreground">{reason}</p> : null}
    {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
  </div>;
}
