/** Server ranges are Unicode code points; DOM selection offsets are UTF-16. */
export const codepointOffset = (text: string, utf16: number) =>
  Array.from(text.slice(0, utf16)).length;
export const utf16Offset = (text: string, codepoints: number) =>
  Array.from(text).slice(0, codepoints).join("").length;
export function fromDisplayPoint(x: number, y: number, rotation: number): [number, number] {
  switch (((rotation % 360) + 360) % 360) {
    case 90:
      return [y, 1000 - x];
    case 180:
      return [1000 - x, 1000 - y];
    case 270:
      return [1000 - y, x];
    default:
      return [x, y];
  }
}
export function normalizedBox(a: [number, number], b: [number, number]): number[] {
  return [
    Math.min(a[0], b[0]),
    Math.min(a[1], b[1]),
    Math.max(a[0], b[0]),
    Math.max(a[1], b[1]),
  ].map((n) => Math.max(0, Math.min(1000, n)));
}
export function bboxUnionRatio(boxes: number[][]): number {
  const xs = Array.from(new Set(boxes.flatMap((b) => [b[0], b[2]]))).sort((a, b) => a - b);
  let area = 0;
  for (let i = 0; i < xs.length - 1; i++) {
    const left = xs[i],
      right = xs[i + 1],
      intervals = boxes
        .filter((b) => b[0] < right && b[2] > left)
        .map((b) => [b[1], b[3]])
        .sort((a, b) => a[0] - b[0]);
    let end = -1,
      height = 0;
    for (const [low, high] of intervals) {
      height += Math.max(0, high - Math.max(low, end));
      end = Math.max(end, high);
    }
    area += (right - left) * height;
  }
  return area / 1_000_000;
}

export async function insideContextHash(text: string, offset: number): Promise<string> {
  const points = Array.from(text);
  const context =
    points.slice(Math.max(0, offset - 12), offset).join("") +
    "\0" +
    points.slice(offset, offset + 12).join("");
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(context));
  return (
    "sha256:" + Array.from(new Uint8Array(bytes), (v) => v.toString(16).padStart(2, "0")).join("")
  );
}

export function correctionChange(oldText: string, newText: string, limit = 256) {
  let old = Array.from(oldText),
    next = Array.from(newText),
    start = 0,
    end = 0;
  while (start < Math.min(old.length, next.length) && old[start] === next[start]) start++;
  old = old.slice(start);
  next = next.slice(start);
  while (
    end < Math.min(old.length, next.length) &&
    old[old.length - end - 1] === next[next.length - end - 1]
  )
    end++;
  if (end) {
    old = old.slice(0, -end);
    next = next.slice(0, -end);
  }
  let count = limit + 1;
  if (Math.abs(old.length - next.length) <= limit) {
    let previous = new Map<number, number>();
    for (let j = 0; j <= Math.min(next.length, limit); j++) previous.set(j, j);
    for (let i = 1; i <= old.length; i++) {
      const current = new Map<number, number>();
      if (i <= limit) current.set(0, i);
      for (let j = Math.max(1, i - limit); j <= Math.min(next.length, i + limit); j++)
        current.set(
          j,
          Math.min(
            (previous.get(j) ?? limit + 1) + 1,
            (current.get(j - 1) ?? limit + 1) + 1,
            (previous.get(j - 1) ?? limit + 1) + (old[i - 1] === next[j - 1] ? 0 : 1),
          ),
        );
      previous = current;
      if (Math.min(...current.values()) > limit) break;
    }
    count = Math.min(previous.get(next.length) ?? limit + 1, limit + 1);
  }
  return { start, oldText: old.join(""), text: next.join(""), count };
}
