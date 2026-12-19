import type {PageBox} from "@/components/result-view/OriginalPage";
import type {CitationLocation} from "./knowledge-source-preview";

export type LocationPage = NonNullable<CitationLocation["citation_location"]>["pages"][number];

export function boxesForViewport(page: LocationPage | undefined, viewport: {width: number; height: number; rotation: number; view: number[]}): PageBox[] {
  const geometry = page?.geometry;
  if (!geometry || geometry.rotation !== viewport.rotation
      || Math.abs(geometry.width - viewport.width) > 0.5
      || Math.abs(geometry.height - viewport.height) > 0.5
      || !geometry.pdf_view || geometry.pdf_view.length !== viewport.view.length
      || geometry.pdf_view.some((value, index) => Math.abs(value - viewport.view[index]) > 0.5)) return [];
  return page.boxes.flatMap(({bbox}, index) => {
    const [x, y, right, bottom] = bbox;
    if (!bbox.every(Number.isFinite) || x < 0 || y < 0 || right > 1000 || bottom > 1000 || right <= x || bottom <= y) return [];
    return [{id: String(index), box: [x / 10, y / 10, (right - x) / 10, (bottom - y) / 10]}];
  });
}
