import type { PatientRecordUnit } from "./api";

export type ReadMode = "original" | "transcript" | "compare";
export type PageFilter = "all" | "needs_review" | "low_confidence" | "failed" | "suspected_blank";
export type DisplayBox = [number, number, number, number];

/** PNG is rendered at 2 pixels per display point. Percentages survive CSS zoom. */
export function unitBoxPixels(unit: PatientRecordUnit, renderScale = 2): DisplayBox | null {
  const coordinates = unit.coordinates;
  const geometry = coordinates?.geometry;
  const box = coordinates?.bbox;
  if (!geometry || !box || box.length !== 4 || !box.every(Number.isFinite)) return null;
  if (coordinates?.can_highlight === false) return null;
  if (coordinates?.can_highlight !== true &&
      (unit.quality?.location_quality === "needs_review" || unit.quality?.location_quality === "unavailable")) return null;
  const [x0, y0, x1, y1] = box;
  if (x0 >= x1 || y0 >= y1 || renderScale <= 0) return null;
  let corners: number[][];
  if (coordinates.coordinate_space === "mineru_normalized_1000") {
    corners = [[x0, y0], [x1, y1]].map(([x, y]) => [
      x * geometry.display_width / 1000, y * geometry.display_height / 1000,
    ]);
  } else if (coordinates.coordinate_space === "pymupdf_unrotated_points" ||
             coordinates.coordinate_space === "pymupdf_unrotated_points_candidate") {
    const matrix = geometry.rotation_matrix;
    if (matrix?.length !== 6 || !matrix.every(Number.isFinite)) return null;
    const [a, b, c, d, e, f] = matrix;
    corners = [[x0, y0], [x0, y1], [x1, y0], [x1, y1]]
      .map(([x, y]) => [a * x + c * y + e, b * x + d * y + f]);
  } else return null;
  const xs = corners.map(([x]) => x);
  const ys = corners.map(([, y]) => y);
  const left = Math.min(...xs), top = Math.min(...ys);
  const right = Math.max(...xs), bottom = Math.max(...ys);
  if (left < 0 || top < 0 || right > geometry.display_width || bottom > geometry.display_height) return null;
  return [left, top, right - left, bottom - top].map((value) => value * renderScale) as DisplayBox;
}

export function unitBoxPercent(unit: PatientRecordUnit): DisplayBox | null {
  const pixels = unitBoxPixels(unit, 2);
  const geometry = unit.coordinates?.geometry;
  if (!pixels || !geometry?.display_width || !geometry.display_height) return null;
  return [
    pixels[0] / (geometry.display_width * 2) * 100,
    pixels[1] / (geometry.display_height * 2) * 100,
    pixels[2] / (geometry.display_width * 2) * 100,
    pixels[3] / (geometry.display_height * 2) * 100,
  ];
}

export type TableCell = { text: string; rowSpan: number; colSpan: number; header: boolean };

/** Parse only table cells, then let React escape every cell's text. */
export function safeTableRows(html: string): TableCell[][] | null {
  if (typeof DOMParser === "undefined") return null;
  const document = new DOMParser().parseFromString(html, "text/html");
  const table = document.querySelector("table");
  if (!table) return null;
  const rows = Array.from(table.querySelectorAll("tr"));
  if (!rows.length || rows.length > 500) return null;
  const parsed = rows.map((row) => Array.from(row.children)
    .filter((cell) => cell.tagName === "TD" || cell.tagName === "TH")
    .map((cell) => {
      const span = (name: string) => {
        const value = Number(cell.getAttribute(name) ?? 1);
        return Number.isInteger(value) && value >= 1 && value <= 100 ? value : 1;
      };
      const clone = cell.cloneNode(true) as Element;
      clone.querySelectorAll("script,style,svg,iframe,object,template").forEach((node) => node.remove());
      return { text: clone.textContent?.trim() ?? "", rowSpan: span("rowspan"),
        colSpan: span("colspan"), header: cell.tagName === "TH" };
    })).filter((row) => row.length > 0);
  return parsed.length ? parsed : null;
}

// Coverage regions are in display coordinates, matching the rendered original.
export function uncoveredBoxes(page: import("./api").PatientRecordPage | null | undefined): number[][] {
  const geometry = page?.geometry;
  if (!geometry || !(geometry.display_width > 0) || !(geometry.display_height > 0)) return [];
  return (page?.quality_signals ?? []).flatMap((signal) => {
    if (signal.code !== "uncovered_content" || !signal.triggered) return [];
    const value = signal.value as { regions?: { visual_bbox?: number[]; coordinate_space?: string }[] } | undefined;
    return (value?.regions ?? []).flatMap((region) => {
      const b = region.visual_bbox;
      if (region.coordinate_space !== "pymupdf_display_points" || !b || b.length !== 4 ||
        !b.every(Number.isFinite) || b[0] < 0 || b[1] < 0 || b[2] <= b[0] || b[3] <= b[1] ||
        b[2] > geometry.display_width || b[3] > geometry.display_height) return [];
      return [[b[0] / geometry.display_width * 100, b[1] / geometry.display_height * 100,
        (b[2] - b[0]) / geometry.display_width * 100, (b[3] - b[1]) / geometry.display_height * 100]];
    });
  });
}
