"use client";

/**
 * 文件格式图标与格式文字 —— 从 FileTable 里抽出来的公共件。
 *
 * 用户口径（2026-09-29）："图标给你生成好了" —— 素材是 5 张（PDF / Word / Excel / PPT / 通用文档），
 * 已逐个裁出、缩到 2 倍显示尺寸，存 `frontend/public/file-icons/{pdf,doc,xls,ppt,file}.png`
 * （各 44×53、白底，2–4KB）；显示 21×25，和参考稿里图标大小一致。
 *
 * 用户口径（2026-09-30）：切片预览面板标题前的图标要**和文件列表里那颗对应**，
 * 并且"别的类型（表格 / Word）也要有对应图标" —— 所以抽成公共件，两个地方共用同一份映射，
 * 不会再出现"列表是 Word 图标、面板却是通用图标"这种不一致。
 * 未知扩展名一律落到通用文档图标 `file.png`。
 */

const FORMAT_ICON_KEY: Record<string, string> = {
  pdf: "pdf",
  doc: "doc",
  docx: "doc",
  xls: "xls",
  xlsx: "xls",
  csv: "xls",
  ppt: "ppt",
  pptx: "ppt",
};

const FORMAT_LABEL: Record<string, string> = {
  pdf: "PDF",
  doc: "DOC",
  docx: "DOCX",
  xls: "XLS",
  xlsx: "XLSX",
  csv: "CSV",
  ppt: "PPT",
  pptx: "PPTX",
  md: "MD",
  txt: "TXT",
};

/** 扩展名 → { 类型列的文字, 图标文件路径 }。纯展示，不新增接口、不改筛选口径。 */
export function fileFormatOf(name: string): { label: string; src: string } {
  const ext = (name.split(".").pop() || "").toLowerCase();
  return {
    label: FORMAT_LABEL[ext] ?? (ext ? ext.toUpperCase() : "FILE"),
    src: `/file-icons/${FORMAT_ICON_KEY[ext] ?? "file"}.png`,
  };
}

export function FileFormatIcon({
  name,
  width = 21,
  height = 25,
  className,
}: {
  name: string;
  width?: number;
  height?: number;
  className?: string;
}) {
  return (
    // eslint-disable-next-line @next/next/no-img-element -- 固定的 5 张本地图标，不需要 next/image 优化
    <img
      src={fileFormatOf(name).src}
      alt=""
      width={width}
      height={height}
      className={className ? `shrink-0 select-none ${className}` : "shrink-0 select-none"}
      data-testid="library-file-format-icon"
    />
  );
}
