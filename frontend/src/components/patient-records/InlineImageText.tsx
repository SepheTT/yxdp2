import React, { Fragment } from "react";

export type InlineImage = {
  bbox: number[]; char_offset: number; kind: "signature" | "handwriting_inline" | "other";
};
const labels = { signature: "［签名］", handwriting_inline: "［手写内容未识别——可能改变本句的肯定或否定（例如“拒绝”），以原页为准］", other: "［图片，见原页］" };

/** Offsets are Python Unicode code points into the unchanged transcription. */
export function InlineImageText({ text, images = [] }: { text: string; images?: InlineImage[] }) {
  const chars = Array.from(text);
  let start = 0;
  const parts = [...images].sort((a, b) => a.char_offset - b.char_offset).map((image, index) => {
    if (!Number.isInteger(image.char_offset) || image.char_offset < start || image.char_offset > chars.length) return null;
    const before = chars.slice(start, image.char_offset).join("");
    start = image.char_offset;
    return <Fragment key={index}>{before}<span className="rounded bg-amber-100 px-0.5 text-amber-800 dark:bg-amber-950 dark:text-amber-200"
      data-system-annotation="inline-image" title="系统位置标注，不是原文，不能作为原文引用">{labels[image.kind]}</span></Fragment>;
  });
  return <>{parts}{chars.slice(start).join("")}</>;
}
