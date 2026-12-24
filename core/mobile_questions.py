"""Convert source-backed desktop questions to the three UniSchedule V3 types."""
import re
import unicodedata
from string import ascii_uppercase


_LABEL = re.compile(r"^\s*(?:[（(]\s*([a-zＡ-Ｚａ-ｚ])\s*[）)]|([a-zＡ-Ｚａ-ｚ])\s*[.．、:：)）])\s*", re.I)
_POSITION = re.compile(
    r"(?:以上|上述|前述|前两|前二|前[三四五]|其余各)(?:各项|选项|说法|答案|几项)?(?:都|均|皆|全|任|无|正确|错误)"
    r"|(?:选项\s*[A-Z]|[A-Z](?:\s*[、和与或及]\s*[A-Z])+(?:项|均|都|皆|正确|错误|$))"
    r"|(?:all|none|both)\s+of\s+the\s+above", re.I | re.M)
_MEDIA = re.compile(r"!\[[^\]]*\]\(|<img\b|\[(?:原表|原图|图片|[^\]]*见原图|原题待识别)\]"
                    r"|如[上下]?图所示|[参详]见[上下]?图|根据[上下]图|图题\s*\d*$", re.I)
_PATH = re.compile(r"file://|(?<![a-z])[a-z]:[\\/]|(?<!\w)/(?:Users|home|mnt|tmp|var)/", re.I)
_CHOICE = {"choice", "single", "multiple", "single_choice", "multiple_choice", "comparison", "matching"}
_TAGS = {"short": "简答题", "blank": "填空题", "definition": "名词解释", "written": "论述题",
         "calculation": "计算题", "judgment": "判断题", "case": "案例分析题"}


def _text(x):
    return x.strip() if isinstance(x, str) else ""


def card(qid, course, title, body, tags, chapter=""):
    """Cards are ungraded. Neither an answer nor options belong on the wire."""
    if not _text(title) or not _text(body):
        raise ValueError("知识卡缺少标题或正文")
    result = dict(id=qid, course=course, type="knowledge_card", stem=title.strip(),
                  content=body.strip(), tags=list(dict.fromkeys(t.strip() for t in tags if _text(t))))
    if _text(chapter):
        result["chapter"] = chapter.strip()
    return result


def _pieces(parts):
    out = []
    for p in parts or ():
        if p.get("type") == "formula_candidate" and p.get("latex"):
            fence = "$$" if p.get("display") else "$"
            out.append(fence + p["latex"] + fence + " " + (p.get("label") or {}).get("display", ""))
        elif p.get("text"):
            out.append(p["text"])
    return "\n".join(out).strip()


def _norm(s):
    return unicodedata.normalize("NFKC", s).upper().strip()


def _options(item, group):
    """Keep original option labels until the answer has been resolved."""
    shared = group.get("options") or []
    own = item.get("options") or []
    pieces = item.get("option_pieces") or {}
    if shared and own and shared != own:
        return [], "题组与本题各有一组选项"
    if pieces:
        return [(_norm(k), _pieces(parts)) for k, parts in pieces.items()], ""
    keys = group.get("keys") or []
    entries = []
    for i, raw in enumerate(shared or own):
        value = _text(raw)
        prefix = _LABEL.match(value)
        label = _norm(prefix[1] or prefix[2]) if prefix else ""
        explicit = _norm(keys[i]) if i < len(keys) else ""
        if label and explicit and label != explicit:
            return [], "共用选项的字母与原文不一致"
        key = explicit or label or ascii_uppercase[i:i+1]
        entries.append((key, value[prefix.end():].strip() if prefix else value))
    return entries, ""


def _answer_keys(answer, mapping, judgment):
    # Normalize only candidate labels, never the strings used for grading.
    raw = re.sub(r"^(?:【?正确答案】?|【?答案】?|答)\s*[:：]?\s*", "", answer)
    if raw in mapping.values():
        by_text = next(k for k, value in mapping.items() if value == raw)
        if _norm(raw) in mapping and _norm(raw) != by_text:
            return []
        return [by_text]
    norm = _norm(raw)
    if judgment:
        match = re.match(r"^(正确|错误|对|错|√|✓|×|✗|TRUE|FALSE|T|F)(?=$|[。.,，:：;；\s])", norm)
        if match:
            yes = {"正确", "对", "√", "✓", "TRUE", "T"}
            valid = yes if match[1] in yes else {"错误", "错", "×", "✗", "FALSE", "F"}
            return [k for k, v in mapping.items() if _norm(v) in valid]
    # Read the leading key only, never hunt for an A/B/C in the explanation.
    header = re.split(r"[。.;；:：\n]|[（(](?:解析|说明|理由)|\s*(?:【?解析】?|因为)", norm, maxsplit=1)[0]
    header = header.strip().strip("()【】").strip()
    if not re.fullmatch(r"[A-Z](?:[,、和与及\s]*[A-Z])*", header):
        return []
    keys = re.findall("[A-Z]", header)
    if len(keys) != len(set(keys)) or not set(keys) <= mapping.keys():
        return []
    return keys


def convert(item, course, qid, *, allow_ai=False):
    """Return (question or None, preview warning). Never call an external model."""
    group = item.get("coach_group") or {}
    parts = [item.get("pieces"), item.get("answer_pieces"), *(item.get("option_pieces") or {}).values()]
    if (any(item.get(k) for k in ("visuals", "answer_visuals", "coach_figures", "coach_answer_figures"))
            or group.get("figures") or any(p.get("asset") or p.get("type", "").endswith("_crop")
                                         for seq in parts if seq for p in seq)):
        return None, "题目依赖图片、表格或答案裁片"
    bad = {"source_text_unavailable", "source_answer_text_unavailable", "insufficient_stem",
           "option_sequence_unverified", "option_content_missing", "answer_option_not_found",
           "referenced_image_not_located"}
    stem = _text(item.get("stem")) or _pieces(parts[0])
    if not stem or item.get("incomplete") or bad.intersection(item.get("fidelity_flags") or ()):
        return None, "原题不完整或待核对"

    source = _text(item.get("answer"))
    detail = _pieces(parts[1])
    ai = not (source or detail)
    answer = source or detail or _text((item.get("exam_reference_answer") or {}).get("answer"))
    if not answer:
        return None, "原题缺少答案"
    if ai and not allow_ai:
        return None, "仅有 AI 参考答案，未勾选导出"

    kind = item.get("type") or ""
    section = (item.get("coach_workbook") or {}).get("section_type") or item.get("section_type") or kind
    judgment = section in ("judgment", "true_false")
    options, warning = _options(item, group)
    if warning:
        return None, warning
    if judgment and not options:
        options = [("A", "正确"), ("B", "错误")]
    choices = bool(options) or section in _CHOICE or kind in _CHOICE
    mapping = dict(options)
    if choices and (len(mapping) < 2 or len(mapping) != len(options)
                    or any(k not in ascii_uppercase or len(k) != 1 or not v for k, v in options)):
        return None, "选项缺失或编号不可靠"

    tag = item.get("exam_tag") or {}
    tags = [tag.get("tag") if tag.get("status") == "done" else "",
            _TAGS.get(kind, "选择题" if choices else "题库练习")]
    chapter = _text(item.get("chapter_name")) or _text(item.get("chapter_label"))
    full_answer = answer
    for extra in (detail, _text(item.get("analysis"))):
        if extra and extra not in full_answer:
            full_answer += "\n\n" + extra
    all_text = "\n".join([stem, full_answer, chapter, *mapping.values(), *filter(None, tags)])
    if _PATH.search(all_text):
        return None, "内容含本机路径"
    if _MEDIA.search(all_text):
        return None, "题目引用了原图或表格"

    keys = _answer_keys(answer, mapping, judgment) if choices else []
    if ai:
        warning = "AI 参考答案，仅供自评"
        full_answer = "【AI 参考答案】\n" + full_answer
    elif choices:
        if len(set(mapping.values())) != len(options):
            warning = "选项内容重复，改为自评卡"
        elif _POSITION.search("\n".join([stem, *mapping.values()])):
            warning = "选项依赖原顺序，改为自评卡"
        elif (not keys or (section in ("multiple", "multiple_choice") and len(keys) < 2)
              or (judgment or section in ("single", "single_choice", "comparison", "matching")) and len(keys) != 1):
            warning = "无法可靠对应选项与答案，改为自评卡"
    if warning or not choices:
        if options:
            stem += "\n" + "\n".join(f"{k}. {v}" for k, v in options)
        return card(qid, course, stem, full_answer, tags, chapter), warning

    # Preserve the source distinction even when the book only prints an answer key.
    original = item.get("option_explanations") or {}
    if not isinstance(original, dict):
        original = {}
    explanations = {}
    for key, value in options:
        explanation = _text(original.get(value)) or _text(original.get(key))
        if not explanation:
            state = "选中" if key in keys else "未选中"
            explanation = f"原文答案{state}此项，未提供逐项解析。"
        if _PATH.search(explanation):
            return None, "解析含本机路径"
        explanations[value] = explanation
    correct = [v for k, v in options if k in keys]
    result = dict(id=qid, course=course, stem=stem, tags=list(filter(None, tags)),
                  type="single_choice" if len(keys) == 1 else "multiple_choice",
                  options=list(mapping.values()), answer=correct[0] if len(keys) == 1 else correct,
                  option_explanations=explanations)
    if chapter:
        result["chapter"] = chapter
    if full_answer != answer or _norm(answer) not in ("".join(keys), "、".join(keys), ",".join(keys)):
        labels = "\n".join(f"{k}. {v}" for k, v in options)
        result["overall_explanation"] = f"原书选项顺序\n{labels}\n\n原文答案\n{full_answer}"
    return result, ""
