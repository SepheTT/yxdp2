/**
 * Shared badge variant mappings — single source of truth for status→variant resolution.
 * Use with <Badge variant={statusBadgeVariant(status)}> instead of hardcoded className.
 */

type BadgeVariant =
  | "default"
  | "secondary"
  | "destructive"
  | "outline"
  | "success"
  | "warning"
  | "danger"
  | "info"
  | "accent";

/** Workflow / pipeline / file-processing status → badge variant */
export function statusBadgeVariant(status: string | null | undefined): BadgeVariant {
  switch (status) {
    case "success":
    case "active":
    case "completed":
    case "ready":
    case "pass":
    case "available":
      return "success";
    case "pending":
    case "queued":
    case "draft":
    case "warning":
      return "warning";
    case "running":
    case "grading":
    case "processing":
      return "info";
    case "failed":
    case "error":
    case "blocked":
    case "missing":
      return "danger";
    case "review":
    case "virtual":
      return "accent";
    case "local":
    case "s3":
    case "oss":
    case "minio":
      return "info";
    default:
      return "secondary";
  }
}

/** User role → badge variant */
export function roleBadgeVariant(role: string | null | undefined): BadgeVariant {
  switch (role) {
    case "admin":
      return "danger";
    case "member":
      return "info";
    case "viewer":
    default:
      return "secondary";
  }
}

/** Marketplace trust level → badge variant */
export function trustBadgeVariant(level: string | null | undefined): BadgeVariant {
  switch (level) {
    case "official":
      return "success";
    case "community":
      return "info";
    case "untrusted":
    default:
      return "secondary";
  }
}

/** Publish / release status → badge variant */
export function publishStatusBadgeVariant(status: string | null | undefined): BadgeVariant {
  switch (status) {
    case "published":
      return "success";
    case "draft":
      return "warning";
    case "archived":
    default:
      return "secondary";
  }
}
