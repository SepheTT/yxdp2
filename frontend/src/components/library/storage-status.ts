import { statusBadgeVariant } from "@/lib/badge-styles";
import type { LibraryFile } from "@/lib/api";

type StorageLike = Pick<
  LibraryFile,
  | "storage_backend"
  | "storage_status"
  | "created_at"
  | "storage_key"
  | "storage_last_checked_at"
  | "stored_file_exists"
  | "stored_file_error"
>;

const STORAGE_STATUS_STALE_HOURS = 24;

function isStaleScanTimestamp(value?: string | null): boolean {
    if (!value) return true;
  const scannedAt = new Date(value);
  if (Number.isNaN(scannedAt.getTime())) return true;
  return Date.now() - scannedAt.getTime() > STORAGE_STATUS_STALE_HOURS * 60 * 60 * 1000;
}

function isRecentCreation(value?: string | null): boolean {
  if (!value) return false;
  const createdAt = new Date(value);
  if (Number.isNaN(createdAt.getTime())) return false;
  return Date.now() - createdAt.getTime() <= STORAGE_STATUS_STALE_HOURS * 60 * 60 * 1000;
}

export function getStorageBackendLabel(storageBackend?: string | null): string {
  switch (storageBackend) {
    case "local":
      return "本地";
    case "virtual":
      return "虚拟";
    case "s3":
      return "S3";
    case "oss":
      return "OSS";
    case "minio":
      return "MinIO";
    default:
      return storageBackend || "-";
  }
}

export function getStorageStatusMeta(file: StorageLike): {
  tone: string;
  label: string;
  detail: string;
} {
  if (file.storage_backend === "virtual") {
    return {
      tone: "virtual",
      label: "虚拟记录",
      detail: "这条记录没有对应的原始文件实体，不参与本地文件扫描。",
    };
  }
  if (
    file.stored_file_error === "STRICT_MODE_REQUIRES_FILE_ROW" ||
    file.stored_file_error === "STRICT_MODE_REQUIRES_STORAGE_KEY" ||
    file.stored_file_error === "RESOLVER_REFUSES_RELATIVE_PATH" ||
    file.stored_file_error === "FILE_REFERENCE_HAS_NO_PATH"
  ) {
    return {
      tone: "warning",
      label: "引用待迁移",
      detail: "这条记录仍依赖旧路径引用或缺少 storage_key。strict 模式下不会按“源文件缺失”处理，需要先补齐 storage_key。",
    };
  }
  if (file.stored_file_error === "FILE_PROBE_FAILED") {
    return {
      tone: "warning",
      label: "探测失败",
      detail: "当前环境暂时无法确认原始文件状态，可能是权限、挂载或文件系统异常，不等同于源文件缺失。",
    };
  }
  if (file.stored_file_error) {
    return {
      tone: "warning",
      label: "状态待确认",
      detail: "这条记录的文件状态探测返回了未识别错误，建议先检查存储环境或重新扫描。",
    };
  }
  if (file.stored_file_exists === true) {
    return {
      tone: "available",
      label: "源文件正常",
      detail: "实时探测确认原始文件仍可读取。",
    };
  }
  if (file.stored_file_exists === false) {
    return {
      tone: "missing",
      label: "源文件缺失",
      detail: "数据库记录仍在，但当前环境下找不到对应原始文件。",
    };
  }
  if (file.storage_status === "missing") {
    return {
      tone: "missing",
      label: "源文件缺失",
      detail: "数据库记录仍在，但最近一次扫描找不到对应原始文件。",
    };
  }
  if (file.storage_status === "available") {
    if (file.stored_file_exists == null) {
      if (!file.storage_last_checked_at && isRecentCreation(file.created_at)) {
        return {
          tone: "available",
          label: "最近上传",
          detail: "文件刚写入本地存储，写入链路已确认可读；完整性扫描时间戳会在后续扫描时补齐。",
        };
      }
      if (isStaleScanTimestamp(file.storage_last_checked_at)) {
        return {
          tone: "warning",
          label: "扫描结果较旧",
          detail: "列表中的状态来自较早的一次完整性扫描；建议打开详情实时确认，或先重新跑一次完整性扫描。",
        };
      }
      return {
        tone: "available",
        label: "最近扫描正常",
        detail: "列表中的状态来自最近一次完整性扫描；打开详情后会再做一次实时确认。",
      };
    }
    return {
      tone: "available",
      label: "源文件正常",
      detail: "最近一次检查确认原始文件仍可读取。",
    };
  }
  return {
    tone: "unknown",
    label: "未扫描",
    detail: "还没有跑过完整性扫描，或暂未刷新到最新结果。",
  };
}

export function getStorageBadgeVariant(file: StorageLike) {
  return statusBadgeVariant(getStorageStatusMeta(file).tone);
}

type AvailabilityLike = StorageLike & Pick<LibraryFile, "lifecycle_status">;

/**
 * One user-facing sentence for the file table's 状态 column.
 *
 * The row used to flatten four technical tokens into one cell — `active`,
 * `索引:success`, `源文件正常`, `本地` — which reads as debug output and is
 * unreadable at a glance. This collapses them into the single question a person
 * actually asks of a row: can I use this file right now?
 *
 * It changes *display* only. 生命周期 / 存储状态 / 索引状态 stay three independent
 * filters, and every raw value is still shown in the detail's 诊断与维护 drawer.
 */
export function getFileAvailabilityLabel(file: AvailabilityLike): {
  label: string;
  tone: "success" | "warning" | "danger" | "secondary";
  detail: string;
} {
  if (file.lifecycle_status === "deleted") {
    return { label: "已删除", tone: "secondary", detail: "这条记录已被标记删除，不再出现在默认列表中。" };
  }
  if (file.lifecycle_status === "archived") {
    return { label: "已归档", tone: "secondary", detail: "这份文件已归档，可在生命周期筛选中查看或恢复。" };
  }
  const storage = getStorageStatusMeta(file);
  if (storage.tone === "missing") {
    return { label: "源文件缺失", tone: "danger", detail: storage.detail };
  }
  if (storage.tone === "warning" || storage.tone === "unknown") {
    return { label: "待确认", tone: "warning", detail: storage.detail };
  }
  return { label: "可用", tone: "success", detail: storage.detail };
}
