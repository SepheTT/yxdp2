#!/usr/bin/env python3
"""
病历结构扫描 + 分段提取 + Checklist 挂载（按标题位置分割版）

核心逻辑：
1. 从 <<<PAGE N>>> 标记构建 字符位置→页码 映射表
2. 全文扫描关键词，记录每个匹配的字符位置
3. 按标题位置切分文本（不按页切，页码只是元数据）
4. 每个标题匹配 = 一个独立 section
5. 为每个 section 加载对应的 checklist 模板

用法：
    python scan_structure.py /input/xxx.parsed.txt
"""

import json
import os
import re
import sys
import copy
from pathlib import Path

# ============================================================
# 第一部分：文书类型定义
# ============================================================

SECTION_DEFS = [
    {
        "section_type": "病案首页",
        "checklist_category": "病案首页",
        "keywords": ["病案首页", "病历首页", "住院病案首页", "出院病案首页"],
        "is_required": True,
        "is_multi_instance": False,
    },
    {
        "section_type": "入院记录",
        "checklist_category": "入院记录",
        "keywords": ["入院记录", "住院记录", "入院病历"],
        "is_required": True,
        "is_multi_instance": False,
    },
    {
        "section_type": "首次病程记录",
        "checklist_category": "首次病程记录",
        "keywords": ["首次病程记录", "首次病程"],
        "is_required": True,
        "is_multi_instance": False,
    },
    {
        "section_type": "日常病程记录",
        "checklist_category": "日常病程记录",
        "keywords": ["日常病程记录", "病程记录", "病程录"],
        "is_required": True,
        "is_multi_instance": True,
    },
    {
        "section_type": "上级医师查房记录",
        "checklist_category": "上级医师查房记录",
        "keywords": ["上级医师查房", "主任医师查房", "副主任医师查房", "主治医师查房", "三级查房"],
        "is_required": True,
        "is_multi_instance": True,
    },
    {
        "section_type": "出院记录",
        "checklist_category": "出院记录",
        "keywords": ["出院记录", "出院小结", "出院摘要"],
        "is_required": True,
        "is_multi_instance": False,
    },
    {
        "section_type": "手术记录",
        "checklist_category": None,
        "keywords": ["手术记录", "手术操作记录"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "知情同意书",
        "checklist_category": "知情同意书",
        "keywords": [
            "知情同意书", "告知同意书",
            "手术同意书", "麻醉同意书", "麻醉知情同意",
            "检查.*知情同意", "治疗.*知情同意",
            "检查.*同意书", "治疗.*同意书",
            "自费.*同意书", "自费.*告知书",
            "授权委托书",
            "医患协议书",
            "陪护.*告知同意书", "陪护.*告知书",
        ],
        "is_required": True,
        "is_multi_instance": True,
    },
    {
        "section_type": "检查检验报告",
        "checklist_category": "检查检验报告",
        "keywords": [
            "检查报告", "检验报告", "报告单",
            "超声.*报告", "超声.*诊断", "B超.*报告", "彩超.*报告",
            "心电图.*报告",
            "CT.*报告", "MRI.*报告", "X线.*报告", "X光.*报告",
            "胃镜.*报告", "肠镜.*报告", "支气管镜.*报告", "内镜.*报告",
            "病理报告", "病理诊断报告",
            "检验结果", "化验报告",
        ],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "住院个人信息确认单",
        "checklist_category": None,
        "keywords": ["个人信息确认", "住院信息确认", "患者信息确认"],
        "is_required": False,
        "is_multi_instance": False,
    },
    {
        "section_type": "护理记录",
        "checklist_category": None,
        "keywords": ["护理记录", "护理单"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "医嘱单",
        "checklist_category": None,
        "keywords": ["医嘱单", "长期医嘱", "临时医嘱"],
        "is_required": False,
        "is_multi_instance": True,
    },
]


# ============================================================
# 第二部分：页码映射
# ============================================================

_PAGE_MARKER = re.compile(r"^<<<PAGE\s+(\d+)>>>$", re.MULTILINE)


def build_page_map(text: str) -> list[tuple[int, int]]:
    """构建 [(char_position, page_no), ...] 映射表，按位置排序。

    如果没有页码标记（旧版兼容），返回 [(0, 1)]。
    """
    markers = list(_PAGE_MARKER.finditer(text))
    if not markers:
        return [(0, 1)]
    return [(m.start(), int(m.group(1))) for m in markers]


def pos_to_page(pos: int, page_map: list[tuple[int, int]]) -> int:
    """根据字符位置查找所在页码。"""
    page = 1
    for marker_pos, page_no in page_map:
        if marker_pos > pos:
            break
        page = page_no
    return page


def pos_to_pages(start: int, end: int, page_map: list[tuple[int, int]]) -> list[int]:
    """根据起止位置计算跨越的所有页码。"""
    pages = set()
    for marker_pos, page_no in page_map:
        if marker_pos >= end:
            break
        if marker_pos >= start or page_no == pos_to_page(start, page_map):
            pages.add(page_no)
    if not pages:
        pages.add(pos_to_page(start, page_map))
    return sorted(pages)


def strip_page_markers(text: str) -> str:
    """去掉 <<<PAGE N>>> 标记行，返回纯文本。"""
    return _PAGE_MARKER.sub("", text)


# ============================================================
# 第三部分：全文标题扫描
# ============================================================

def _flex_cjk_keyword(kw: str) -> str:
    """允许 CJK 字符之间出现空白：'入院记录' -> '入\\s*院\\s*记\\s*录'。

    适配中文公文常见的"宽松排版"（如 "入  院  记  录" 或换行排版）。
    不影响关键词中的正则元字符（如 '.*'）：仅在两个连续 CJK 字符之间插入 \\s*。
    """
    out: list[str] = []
    for i, ch in enumerate(kw):
        out.append(ch)
        if i + 1 < len(kw):
            nxt = kw[i + 1]
            if "\u4e00" <= ch <= "\u9fff" and "\u4e00" <= nxt <= "\u9fff":
                out.append(r"\s*")
    return "".join(out)


def scan_all_titles(text: str) -> list[dict]:
    """全文扫描所有文书标题关键词。

    不限行长，不限页面。直接在全文上 re.search。
    返回按字符位置排序的匹配列表。
    """
    matches = []

    for sdef in SECTION_DEFS:
        for kw in sdef["keywords"]:
            pattern = re.compile(_flex_cjk_keyword(kw))
            for m in pattern.finditer(text):
                # 提取上下文作为 instance_name
                ctx_start = max(0, m.start() - 10)
                ctx_end = min(len(text), m.end() + 40)
                context = text[ctx_start:ctx_end].replace("\n", " ").strip()

                matches.append({
                    "section_type": sdef["section_type"],
                    "checklist_category": sdef["checklist_category"],
                    "is_required": sdef["is_required"],
                    "matched_keyword": kw,
                    "instance_name": context,
                    "char_pos": m.start(),
                })

    # 按字符位置排序
    matches.sort(key=lambda x: x["char_pos"])

    # 去重：同一位置（±50 字符内）只保留第一个匹配
    deduped = []
    for m in matches:
        if deduped and abs(m["char_pos"] - deduped[-1]["char_pos"]) < 50:
            continue
        deduped.append(m)

    return deduped


# ============================================================
# 第四部分：按标题位置切分 section
# ============================================================

def split_sections(text: str, titles: list[dict], page_map: list[tuple[int, int]]) -> list[dict]:
    """按标题位置切分文本为 section 列表。

    每个标题匹配 = 一个独立 section。
    section 的文本 = 从当前标题位置到下一个标题位置。
    页码根据 page_map 计算，仅作为元数据。
    """
    clean_text = strip_page_markers(text)

    # 需要把 char_pos 从原始文本映射到去掉标记后的文本
    # 简单方法：用原始文本的位置来切分原始文本，然后清理标记
    sections = []
    for i, title in enumerate(titles):
        start = title["char_pos"]
        end = titles[i + 1]["char_pos"] if i + 1 < len(titles) else len(text)

        section_text = text[start:end]
        # 去掉其中的页码标记
        section_text = _PAGE_MARKER.sub("", section_text).strip()

        pages = pos_to_pages(start, end, page_map)

        sections.append({
            "section_type": title["section_type"],
            "checklist_category": title["checklist_category"],
            "is_required": title["is_required"],
            "instance_name": title["instance_name"],
            "pages": pages,
            "text": section_text,
            "char_count": len(section_text),
            "evidence": f"关键词匹配：'{title['matched_keyword']}' 在第 {pages[0]} 页",
        })

    # 最小长度过滤：< 100 字符的 section 合并到前一个
    filtered = []
    for sec in sections:
        if sec["char_count"] < 200 and filtered:
            prev = filtered[-1]
            prev["text"] = prev["text"] + "\n" + sec["text"]
            prev["char_count"] = len(prev["text"])
            all_pages = set(prev["pages"] + sec["pages"])
            prev["pages"] = sorted(all_pages)
        else:
            filtered.append(sec)
    sections = filtered

    # 合并连续同类型的 non-multi-instance section
    type_multi = {}
    for sd in SECTION_DEFS:
        type_multi[sd["section_type"]] = sd.get("is_multi_instance", True)

    merged = []
    for sec in sections:
        st = sec["section_type"]
        if merged and merged[-1]["section_type"] == st and not type_multi.get(st, True):
            prev = merged[-1]
            prev["text"] = prev["text"] + "\n" + sec["text"]
            prev["char_count"] = len(prev["text"])
            prev["pages"] = sorted(set(prev["pages"] + sec["pages"]))
        else:
            merged.append(sec)
    sections = merged

    return sections


# ============================================================
# 第五部分：未识别文书检测
# ============================================================

def find_not_identified(sections: list[dict]) -> list[dict]:
    """检测必需但未识别到的文书类型"""
    found_types = set(s["section_type"] for s in sections)
    not_found = []
    seen = set()
    for sdef in SECTION_DEFS:
        st = sdef["section_type"]
        if st in seen:
            continue
        seen.add(st)
        if sdef["is_required"] and st not in found_types:
            not_found.append({
                "section_type": st,
                "note": "当前上传文件中未识别到此文书",
            })
    return not_found


# ============================================================
# 第六部分：Checklist 加载与挂载
# ============================================================

def load_checklists(checklist_dir: str) -> dict:
    checklists = {}
    checklist_path = Path(checklist_dir)
    if not checklist_path.exists():
        print(f"WARNING: checklist directory not found: {checklist_dir}", file=sys.stderr)
        return checklists

    for f in checklist_path.glob("*.json"):
        try:
            with open(f, "r", encoding="utf-8") as fp:
                cl = json.load(fp)
                checklists[f.stem] = cl
        except Exception as e:
            print(f"WARNING: failed to load checklist {f}: {e}", file=sys.stderr)

    return checklists


def attach_checklists(sections: list[dict], checklists: dict) -> list[dict]:
    for sec in sections:
        cat = sec.get("checklist_category")
        if cat and cat in checklists:
            cl = copy.deepcopy(checklists[cat])
            cl["section_instance"] = sec["instance_name"]
            sec["checklist"] = cl
        else:
            sec["checklist"] = None
    return sections


# ============================================================
# 第七部分：主函数
# ============================================================

def main():
    if len(sys.argv) < 2:
        print("用法: python scan_structure.py <parsed_text_file>")
        sys.exit(1)

    input_file = sys.argv[1]
    script_dir = Path(__file__).parent
    checklist_dir = script_dir / "checklists"

    with open(input_file, "r", encoding="utf-8") as f:
        text = f.read()

    print(f"[scan_structure] 读取文件: {input_file} ({len(text)} 字符)", file=sys.stderr)

    # Step 1: 构建页码映射
    page_map = build_page_map(text)
    print(f"[scan_structure] 页码标记: {len(page_map)} 个", file=sys.stderr)

    # Step 2: 全文扫描标题
    titles = scan_all_titles(text)
    print(f"[scan_structure] 扫描到 {len(titles)} 个标题", file=sys.stderr)

    # Step 3: 按标题位置切分 section
    sections = split_sections(text, titles, page_map)
    print(f"[scan_structure] 切分为 {len(sections)} 个 section", file=sys.stderr)

    # Step 4: 加载 & 挂载 checklist
    checklists = load_checklists(str(checklist_dir))
    print(f"[scan_structure] 加载了 {len(checklists)} 个 checklist 模板", file=sys.stderr)
    sections = attach_checklists(sections, checklists)

    # Step 5: 检测未识别文书
    not_identified = find_not_identified(sections)

    # ---- 输出 ----
    work_dir = "/work"
    os.makedirs(work_dir, exist_ok=True)

    summary_sections = []
    stats = {"has_checklist": 0, "no_checklist": 0, "total_checklist_items": 0}

    for i, sec in enumerate(sections):
        has_cl = sec["checklist"] is not None
        cl_items = len(sec["checklist"]["items"]) if has_cl else 0

        section_file = {
            "index": i,
            "section_type": sec["section_type"],
            "instance_name": sec["instance_name"],
            "pages": sec["pages"],
            "char_count": sec["char_count"],
            "text": sec["text"],
            "checklist": sec["checklist"],
        }
        section_path = os.path.join(work_dir, f"section_{i}.json")
        with open(section_path, "w", encoding="utf-8") as f:
            json.dump(section_file, f, ensure_ascii=False, indent=2)

        summary_sections.append({
            "index": i,
            "file": f"section_{i}.json",
            "section_type": sec["section_type"],
            "instance_name": sec["instance_name"],
            "pages": sec["pages"],
            "char_count": sec["char_count"],
            "has_checklist": has_cl,
            "checklist_items": cl_items,
            "evidence": sec.get("evidence", ""),
        })

        if has_cl:
            stats["has_checklist"] += 1
            stats["total_checklist_items"] += cl_items
        else:
            stats["no_checklist"] += 1

    # ---- Batch 输出：按 checklist_category 分组，每 batch 最多 5 个 section ----
    MAX_SECTIONS_PER_BATCH = 3

    CATEGORY_PINYIN = {
        "病案首页": "binganshouye",
        "入院记录": "ruyuanjilu",
        "首次病程记录": "shoucibingcheng",
        "日常病程记录": "richangbingcheng",
        "上级医师查房记录": "shangjichafang",
        "出院记录": "chuyuanjilu",
        "知情同意书": "zhiqingtongyi",
        "检查检验报告": "jianchabaogao",
    }

    # 按 checklist_category 分组
    category_groups: dict[str, list[dict]] = {}
    for i, sec in enumerate(sections):
        cat = sec.get("checklist_category")
        if not cat or not sec.get("checklist"):
            continue
        category_groups.setdefault(cat, []).append({
            "section_index": i,
            "instance_name": sec["instance_name"],
            "pages": sec["pages"],
            "char_count": sec["char_count"],
            "text": sec["text"],
        })

    # 输出 batch 文件，超过 MAX_SECTIONS_PER_BATCH 的自动拆分
    batches_summary = []
    for cat, secs in category_groups.items():
        pinyin = CATEGORY_PINYIN.get(cat, cat)
        total_chunks = (len(secs) + MAX_SECTIONS_PER_BATCH - 1) // MAX_SECTIONS_PER_BATCH

        for chunk_idx in range(0, len(secs), MAX_SECTIONS_PER_BATCH):
            chunk = secs[chunk_idx:chunk_idx + MAX_SECTIONS_PER_BATCH]

            if total_chunks == 1:
                batch_filename = f"batch_{pinyin}.json"
            else:
                batch_filename = f"batch_{pinyin}_{chunk_idx // MAX_SECTIONS_PER_BATCH + 1}.json"

            batch_data = {
                "checklist_category": cat,
                "batch_file": batch_filename,
                "checklist": copy.deepcopy(checklists.get(cat, {})),
                "sections": [
                    {
                        "section_index": idx,
                        "instance_name": s["instance_name"],
                        "pages": s["pages"],
                        "char_count": s["char_count"],
                        "text": s["text"],
                    }
                    for idx, s in enumerate(chunk)
                ],
            }
            batch_path = os.path.join(work_dir, batch_filename)
            with open(batch_path, "w", encoding="utf-8") as f:
                json.dump(batch_data, f, ensure_ascii=False, indent=2)

            total_chars = sum(s["char_count"] for s in chunk)
            cl_items = len(checklists.get(cat, {}).get("items", []))
            batches_summary.append({
                "file": batch_filename,
                "checklist_category": cat,
                "section_count": len(chunk),
                "total_chars": total_chars,
                "checklist_items": cl_items,
            })

    print(f"[scan_structure] 输出 {len(batches_summary)} 个 batch 文件", file=sys.stderr)

    # ---- scan_summary.json ----
    summary = {
        "source_file": os.path.basename(input_file),
        "total_chars": len(text),
        "total_pages": len(page_map),
        "sections_found": len(sections),
        "sections": summary_sections,
        "batches": batches_summary,
        "not_identified_in_file": not_identified,
        "summary": stats,
    }
    summary_path = os.path.join(work_dir, "scan_summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print(f"[scan_structure] 输出: {summary_path} + {len(sections)} section + {len(batches_summary)} batch", file=sys.stderr)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
