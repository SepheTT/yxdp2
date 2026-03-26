#!/usr/bin/env python3
"""
病历结构扫描 + 分段提取 + Checklist 挂载（逐页扫描版）

功能：
1. 按 <<<PAGE N>>> 标记解析页面结构
2. 逐页做关键词匹配，识别每页包含的文书类型
3. 连续同类型页面归组为一个 section
4. 为每个 section 加载对应的 checklist 模板
5. 输出 scan_summary.json + section_N.json 供 LLM 逐段分析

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
        "checklist_category": "病程记录",
        "keywords": ["首次病程记录", "首次病程"],
        "is_required": True,
        "is_multi_instance": False,
    },
    {
        "section_type": "日常病程记录",
        "checklist_category": "病程记录",
        "keywords": ["日常病程记录", "病程记录", "病程录"],
        "is_required": True,
        "is_multi_instance": True,
    },
    {
        "section_type": "上级医师查房记录",
        "checklist_category": "病程记录",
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
            "知情同意书", "知情同意", "告知同意书", "告知书",
            "手术同意书", "麻醉同意书",
            "检查.*同意书", "治疗.*同意书",
            "自费.*同意书", "自费.*告知",
            "授权委托书", "委托书",
            "医患协议", "医患沟通",
            "陪护.*告知", "陪护.*同意",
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
# 第二部分：页面解析
# ============================================================

_PAGE_MARKER = re.compile(r"^<<<PAGE\s+(\d+)>>>$", re.MULTILINE)


def parse_pages(text: str) -> list[dict]:
    """按 <<<PAGE N>>> 标记切分文本为页面列表。

    如果文本中没有标记（兼容旧版），回退到把整个文本当作一页。
    返回 [{"page_no": 1, "text": "..."}, ...]
    """
    markers = list(_PAGE_MARKER.finditer(text))
    if not markers:
        # 旧版兼容：无标记，全文当一页
        return [{"page_no": 1, "text": text.strip()}]

    pages = []
    for i, m in enumerate(markers):
        page_no = int(m.group(1))
        start = m.end()
        end = markers[i + 1].start() if i + 1 < len(markers) else len(text)
        page_text = text[start:end].strip()
        pages.append({"page_no": page_no, "text": page_text})

    return pages


# ============================================================
# 第三部分：逐页文书识别
# ============================================================

def identify_page(page_text: str) -> list[dict]:
    """对一个页面的全文做关键词匹配，返回该页识别到的文书类型列表。

    不做行长限制。整页文本（通常 200-500 字符）直接 re.search。
    一个页面可能识别出多个文书类型。
    """
    found = []
    seen_types = set()

    for sdef in SECTION_DEFS:
        for kw in sdef["keywords"]:
            pattern = re.compile(kw)
            m = pattern.search(page_text)
            if m:
                # 提取匹配上下文作为 instance_name
                start = max(0, m.start() - 10)
                end = min(len(page_text), m.end() + 40)
                context = page_text[start:end].replace("\n", " ").strip()

                if sdef["section_type"] not in seen_types:
                    found.append({
                        "section_type": sdef["section_type"],
                        "checklist_category": sdef["checklist_category"],
                        "is_required": sdef["is_required"],
                        "is_multi_instance": sdef.get("is_multi_instance", False),
                        "matched_keyword": kw,
                        "matched_context": context,
                    })
                    seen_types.add(sdef["section_type"])
                break  # 该 section_type 已匹配，不再试其他关键词

    return found


# ============================================================
# 第四部分：连续同类型页面归组
# ============================================================

def group_sections(pages: list[dict]) -> list[dict]:
    """把页面的识别结果归组为 section 列表。

    规则：
    - 连续的同类型页面合并为一个 section（如第 1-2 页都是病案首页）
    - 一个页面识别出多个文书 → 拆成多个 section（共享同一页文本）
    - 未识别到任何文书的页面 → 归入前一个 section（可能是续页）
    - is_multi_instance=True 的类型（知情同意书、检查报告等）：
      只在下一页没有新的标题匹配时才合并（续页）。
      一旦下一页有新的标题匹配（即使类型相同），就拆成新 section。
    """
    # 先为每页生成 (page_no, page_text, identified_types) 三元组
    page_items = []
    for page in pages:
        types = identify_page(page["text"])
        page_items.append({
            "page_no": page["page_no"],
            "text": page["text"],
            "types": types,
        })

    sections = []
    for pi in page_items:
        if not pi["types"]:
            # 未识别到文书 → 归入最后一个 section 的续页
            if sections:
                sections[-1]["pages"].append(pi["page_no"])
                sections[-1]["text"] += "\n" + pi["text"]
                sections[-1]["char_count"] = len(sections[-1]["text"])
            continue

        for t in pi["types"]:
            can_merge = False
            if (sections
                    and sections[-1]["section_type"] == t["section_type"]
                    and pi["page_no"] - sections[-1]["pages"][-1] <= 1):
                if t.get("is_multi_instance"):
                    # multi_instance 类型：只有当本页没有新标题匹配时才合并
                    # （即本页是上一份文书的续页，不是新的一份）
                    # 判断依据：本页有标题匹配 → 是新的一份 → 不合并
                    can_merge = False  # 本页有匹配（pi["types"]非空），所以是新实例
                else:
                    # 非 multi_instance 类型（病案首页、入院记录等）：连续同类型合并
                    can_merge = True

            if can_merge:
                sections[-1]["pages"].append(pi["page_no"])
                sections[-1]["text"] += "\n" + pi["text"]
                sections[-1]["char_count"] = len(sections[-1]["text"])
            else:
                sections.append({
                    "section_type": t["section_type"],
                    "checklist_category": t["checklist_category"],
                    "is_required": t["is_required"],
                    "instance_name": t["matched_context"],
                    "pages": [pi["page_no"]],
                    "text": pi["text"],
                    "char_count": len(pi["text"]),
                    "evidence": f"关键词匹配：'{t['matched_keyword']}' 在第 {pi['page_no']} 页",
                })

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
    """加载所有 checklist 模板，返回 {category_name: checklist_dict}"""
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
    """为每个 section 挂载对应的 checklist 模板（deep copy）。"""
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

    # Step 1: 解析页面
    pages = parse_pages(text)
    print(f"[scan_structure] 解析到 {len(pages)} 页", file=sys.stderr)

    # Step 2: 逐页识别 + 归组
    sections = group_sections(pages)
    print(f"[scan_structure] 归组为 {len(sections)} 个 section", file=sys.stderr)

    # Step 3: 加载 & 挂载 checklist
    checklists = load_checklists(str(checklist_dir))
    print(f"[scan_structure] 加载了 {len(checklists)} 个 checklist 模板", file=sys.stderr)
    sections = attach_checklists(sections, checklists)

    # Step 4: 检测未识别文书
    not_identified = find_not_identified(sections)

    # ---- 输出：拆分为 summary + 独立 section 文件 ----
    work_dir = "/work"
    os.makedirs(work_dir, exist_ok=True)

    summary_sections = []
    stats = {"has_checklist": 0, "no_checklist": 0, "total_checklist_items": 0}

    for i, sec in enumerate(sections):
        has_cl = sec["checklist"] is not None
        cl_items = len(sec["checklist"]["items"]) if has_cl else 0

        # 写独立 section 文件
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

        # 收集摘要（不含 text 和 checklist）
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

    # 写 scan_summary.json
    summary = {
        "source_file": os.path.basename(input_file),
        "total_chars": len(text),
        "total_pages": len(pages),
        "sections_found": len(sections),
        "sections": summary_sections,
        "not_identified_in_file": not_identified,
        "summary": stats,
    }
    summary_path = os.path.join(work_dir, "scan_summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print(f"[scan_structure] 输出: {summary_path} + {len(sections)} 个 section 文件", file=sys.stderr)

    # stdout 输出 summary
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
