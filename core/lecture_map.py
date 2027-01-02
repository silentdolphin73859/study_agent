"""Task-local slide map. Search hints never grant read or image permissions."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import math
import re
import unicodedata


VERSION = 1
MAX_SUGGESTIONS = 3              # per source page (compact retrieval hints only)
MAX_PAIRS = 10                   # per deck at the existing summary step
MAX_SUMMARY_PAIRS = 36           # a plan may have several decks
MIN_SCORE = 2.0
KINDS = ("因果", "对比", "条件", "机制", "应用", "例外", "推导")
SIGNAL_RULE = ("课堂提示只作次要排序依据。时长不是考试概率，不改变考纲、题库真题和原文依据；"
               "无匹配不降权。不得据此增加背景、例题数据或揣测教师原话。")
_SKIP = re.compile(r"^(?:(?:课件)?第.{1,5}[章节页]\W*)?(?:课程目录|目录页?|封面|教学目标|教学内容|主要内容|参考文献|致谢|谢谢|contents|outline|references|全章结构|全章总览|章节?总纲|课堂提纲|前言|内容和重点|发展简史|开篇|思考题|questions)", re.I)
_WORD = re.compile(r"[\u3400-\u9fff]{2,}|[a-zα-ω][a-zα-ω0-9]{2,}", re.I)
_NOISE = set("不良反应 适应症 临床应用 作用机制 常用药物 主要内容 治疗 作用 特点 影响 实验 化学 药物 机制 原理 作用特点"
             " 主要 表现 一般 通过 抑制 具有 药理作用 参考文献 注意事项 以下 其他 学习目标 主要用于 临床 常用 常见 原因"
             " 分类 药理学 概述 对比 意义 治疗作用 禁忌症 举例 小结 举例说明 解题思路 药代动力学 本页 本课件 上一页"
             " 这一页 上一节 下一页 教材 补充 课件 解释 反应 发生 可以 不同 同时 增加 减少 形成 结构 the for with"
             " and frac left right mathrm alpha beta sum text displaystyle chapter page http https www com".split())


def _plain(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip()


def _tokens(text):
    """Script-neutral content words and Chinese character shingles, without training data."""
    words = set()
    for raw in _WORD.findall(text.casefold()):
        if raw in _NOISE:
            continue
        if raw[0] < "\u3400":
            if len(raw) <= 32:
                words.add(raw)
            continue
        for width in (2, 3, 4, 5):
            words.update(raw[i:i+width] for i in range(len(raw)-width+1))
    return words - _NOISE


class DeckMap:
    """Immutable, once per deck, shared by all writers and retries for this plan."""

    def __init__(self, pages):
        self.text = {}
        self.terms = {}
        self.postings = defaultdict(list)
        seen = set()
        for page, source in sorted(pages.items()):
            text = _plain(source[:3000])
            key = re.sub(r"\W|\d", "", text)
            if (len(key) < 12 or key in seen or _SKIP.match(text) or
                    len(re.findall(r"\([一二三四五六七八九十]+\)", text[:110])) >= 3):
                continue
            seen.add(key)
            self.text[page] = text
            self.terms[page] = _tokens(text)
            for word in self.terms[page]:
                self.postings[word].append(page)
        count = len(self.text)
        self.idf = {w: math.log((count+1)/len(ids)) for w, ids in self.postings.items()
                    if 2 <= len(ids) <= min(32, max(3, count * .24))}
        self.neighbours = {}
        for page in self.text:
            self.neighbours[page] = self._matches(page)

    def _matches(self, page):
        words = self.terms[page]
        hits = defaultdict(list)
        for word in words & self.idf.keys():
            for other in self.postings[word]:
                if abs(page-other) >= 8:  # never replace local context or count immediate neighbours
                    hits[other].append(word)
        matches = []
        for other, shared in hits.items():
            # Avoid counting all overlapping substrings of one word as multiple clues.
            clues = []
            for word in sorted(shared, key=lambda w: (-min(len(w), 6), -self.idf[w], w)):
                if any(word in prev or (word[-2:] == prev[:2] or prev[-2:] == word[:2]) for prev in clues):
                    continue
                clues.append(word)
                if len(clues) == 5:
                    break
            if not clues:
                continue
            top = clues[0]
            if len(top) < 3 or (len(top) == 3 and len(clues)==1 and len(self.postings[top]) > 3):
                continue
            # A very common heading shared verbatim with dozens of slides is weak evidence.
            if len(clues)==1 and len(self.postings[top]) > max(3,len(self.text)*.09):
                continue
            total = sum(self.idf[t] * min(len(t), 5) for t in clues)
            norm = (max(20, len(words)) * max(20, len(self.terms[other]))) ** .19
            title = sum(top in self.text[p][:24].casefold() for p in (page,other))
            score = total*(1+.18*title)/norm
            if score>=MIN_SCORE and len(top)<=12:
                matches.append((round(score, 4), other, top))
        return sorted(matches, key=lambda x: (-x[0],x[1]))[:6]

    def hints(self, start, end):
        return [(page,q,term) for page in range(start,end+1)
                for _,q,term in self.neighbours.get(page,())[:MAX_SUGGESTIONS]
                if not start<=q<=end]


def signals(file, allowed):
    """Strict numeric projection. Never pass audio transcripts to the model."""
    try:
        from .class_signals import page_signals
        raw = page_signals(file) or {}
    except Exception:  # An optional, unavailable recording index must never block teaching.
        return {}
    result = {}
    if not isinstance(raw,dict):
        return result
    for p, item in raw.items():
        if type(p) is not int or p not in allowed or not isinstance(item,dict):
            continue
        try:
            score,confidence,seconds,emphasis = (float(item.get(k,0)) for k in
                                                  ("score","confidence","seconds","emphasis"))
        except (TypeError, ValueError, OverflowError):
            continue
        if (not 0 <= score <= 1 or not .70 <= confidence <= 1 or not 0 < seconds < 1e7 or
                not 0 <= emphasis < 1e5 or (score < .60 and emphasis < 1)):
            continue
        result[p] = [p,round(score,2),round(confidence,2),round(seconds),int(emphasis)]
    return result


def init_deck(task, key, total):
    """Materialize only the source's text layer. Image-only pages wait for the normal image pass."""
    if key in task.deck_maps:
        return
    source = task.sources[key]
    path = source.get("path")
    if path and source["kind"] == "pdf":
        task._file_pages(key, 1, total)
    if path:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    else:
        digest = hashlib.sha256(json.dumps(task.pages[key],sort_keys=True).encode()).hexdigest()
    task.deck_hashes[key] = digest
    task.deck_maps[key] = DeckMap(task.pages[key])
    task.deck_signals[key] = signals(source["file"],task.pages[key])


def writer_hint(task, key, start, end):
    brief = task.deck_maps[key].hints(start,end)
    signal = [row for p,row in task.deck_signals[key].items() if start<=p<=end]
    text = ("\n本页图注须在本页原图可见，相似图也要分清各页独有的标注。"
            "对比须保留各自的对象、适用条件和例外，勿把可能写成必然，勿从共同机制断言效果叠加。"
            "比较前核对双方原文。勿把两条路径切入点不同写成一方没有某种作用，未提及不等于不存在。"
            "一句有多个结论时把页码紧贴各自支持的分句，跨页因果缺一环则补原页或收窄结论。")
    if brief:
        lines=defaultdict(list)
        for p,q,term in brief:
            lines[p].append(str(q))
        # Compact page locators only; never broadcast the full slide text, images
        # or private classroom transcripts to parallel writers.
        text += ("\n本课件远页线索（本页→候选页），无需逐项读图。先用 coach_find 查本课件，"
                 "每组只选最能解释主线的 1–2 张远页，按单页用 coach_read 核对，勿连读中间页。"
                 "已读原图直接复用，无必要可不选。核实后写「课件第 N 页」并附 refs，其余交汇总判断。\n"
                 +"；".join(str(page)+"→"+",".join(matches) for page,matches in lines.items()))
    if signal:
        text += "\n"+SIGNAL_RULE+"本组[页,权重,匹配置信度,讲授秒数,强调次数]："+json.dumps(sorted(signal))
    return text


def _cites(row, target):
    """Only a verified, visible same-revision citation can replace a summary link."""
    if not row.get("checked_slide_refs"):
        return False
    slide = row["slide"]
    if not all(slide.get(k) and slide[k] == target.get(k) for k in ("source","file","version")):
        return False
    page = target["start"]
    if not any(ref.get("source")==slide["source"] and ref.get("file")==slide["file"]
               and ref.get("version")==slide["version"]
               and ref["start"] <= page <= ref["end"] <= ref["start"]+15
               for ref in row.get("refs",())):
        return False
    return bool(re.search(rf"(?:课件|幻灯片|PPTX?)\s*(?:(?:第\s*)?{page}\s*页|(?:P\.?|页码?|#)\s*{page}(?![\d.]))",
                          row["body"], re.I))


def _edges(rows):
    # The summarizer already sees this same evidence. No extra remote reading pass.
    structure = r"(?:全章结构|章节?总纲|课程目录|章节?目录|致谢|参考文献|分类总览|教学目标|章节?提纲|习题目录|封面页)"
    index = DeckMap({p: row["title"]+" "+row["body"].split("\n## 补充",1)[0][:220]
                     for p,row in rows.items() if not re.search(structure, row["title"])})
    options = []
    for p, matches in index.neighbours.items():
        for score, q, term in matches[:3]:
            if q<=p or not any(other==p for _,other,_ in index.neighbours[q][:3]):
                continue
            if _cites(rows[p],rows[q].get("slide",{})) and _cites(rows[q],rows[p].get("slide",{})):
                continue
            options.append((-score,p,q,term))
    used=defaultdict(int)
    chosen=[]
    for _,p,q,term in sorted(options):
        if used[p]>=2 or used[q]>=2 or used[term]:
            continue
        chosen.append([p,q])
        used[p]+=1;used[q]+=1;used[term]+=1
        if len(chosen)>=MAX_PAIRS:
            break
    return chosen


def summary_hint(task):
    by_deck = defaultdict(dict)
    for row in task.staged:
        slide = row.get("slide")
        if slide:
            by_deck[slide["source"]][slide["start"]] = row
    task.link_options = {}
    remaining = MAX_SUMMARY_PAIRS
    for key,rows in by_deck.items():
        if not remaining:
            break
        limit = min(MAX_PAIRS,max(1,remaining//(len(by_deck)-len(task.link_options))))
        pairs = _edges(rows)[:limit]
        task.link_options[key] = pairs
        remaining -= len(pairs)
    if not any(task.link_options.values()):
        return ""
    return ("\n本课件可选跨页联系（按 scope 区分，以下仅为候选页对）："
            +json.dumps(task.link_options,separators=(",",":"))+
            "。以已核验的两页正文为准，存在明确因果、对比、条件、机制、应用、例外或推导关系时，"
            "才在该 scope 的记忆清单条目加 links 数组，每项 [较小页码,较大页码,关系名]。"
            "仅用所列页对和关系名。保留每页的适用条件与例外，勿把不同情形写成绝对对立。"
            "有歧义先用 coach_draft 查看，不确定就省略。不要重写正文。")


def approved_links(task, key, links):
    options = getattr(task,"link_options",{}).get(key,[])
    if not options or not isinstance(links,list):
        return []
    accepted = {}
    for item in links[:MAX_PAIRS]:
        if not isinstance(item,list) or len(item)!=3:
            continue
        a,b,kind = item
        if (type(a) is int and type(b) is int and [a,b] in options and kind in KINDS
                and (key,a) in task.opened and (key,b) in task.opened
                and (not task.visual_deck(key) or (
                     (key,a) in task.picture_checked and (key,b) in task.picture_checked))):
            accepted[(a,b)] = [a,b,kind]
    return list(accepted.values())


def link_rows(pages, memories):
    """Associate approved edges with each endpoint for single-point exports and the reader."""
    for file,memory in memories.items():
        for a,b,kind in memory.pop("_approved_links",[]):
            left,right = pages.get((file,a)),pages.get((file,b))
            if not left or not right:
                continue
            if not left["slide"].get("version") or left["slide"]["version"] != right["slide"].get("version"):
                continue
            for source,target in ((left,b),(right,a)):
                source.setdefault("related_pages",[]).append({"page":target,"kind":kind})


def chapter_hint(task, lecture):
    """Project reliable page metadata onto the current chapter. Never query a different deck."""
    task.classroom_candidates = []
    selected = {s["file"]: (key,s) for key,s in task.sources.items() if s["category"]=="课件"}
    titles = defaultdict(dict)
    versions = {}
    for row in lecture if isinstance(lecture,list) else []:
        if not isinstance(row,dict) or not isinstance(row.get("slide"),dict):
            continue
        slide = row["slide"]
        file, page = slide.get("file"), slide.get("start")
        if not isinstance(file,str) or type(page) is not int or page<=0 or (selected and file not in selected):
            continue
        if file not in versions:
            try:
                path = (task.raw_dir / file).resolve()
                if not path.is_relative_to(task.raw_dir) or not path.is_file():
                    versions[file] = None
                    continue
                stat = path.stat()
                versions[file] = f"{stat.st_size}:{stat.st_mtime_ns}"
            except (OSError,ValueError):
                versions[file] = None
        if versions[file] and slide.get("version")==versions[file]:
            titles[file][page] = _plain(str(row.get("title","")))[:28]
    candidates = []
    for file in sorted(set(titles)|set(selected)):
        # A selected deck can be used before its first lecture exists. Source
        # data must still be verified by the task when it makes a citation.
        key = selected[file][0] if file in selected else file.rsplit("/",1)[-1][:45]
        hints = signals(file,range(1,10**6) if file in selected else titles[file])
        if not hints:
            continue
        if file in selected:
            # Avoid triggering OCR or text extraction for this optional signal.
            source = selected[file][1]
            try:
                if source["kind"] == "pdf":
                    import pymupdf
                    with pymupdf.open(source["path"]) as doc:
                        total = len(doc)
                elif source["kind"] == "pptx":
                    from pptx import Presentation
                    total = len(Presentation(source["path"]).slides)
                else:
                    continue
            except Exception:
                continue
            hints = {p:row for p,row in hints.items() if p<=total}
        for p, row in hints.items():
            candidates.append([key,*row,titles[file].get(p,"")])
    if not candidates:
        return ""
    candidates.sort(key=lambda r: (-r[2],-r[3],-r[5],r[0],r[1]))
    # Reuse this exact ordered snapshot in the task receipt. Do not infer
    # adoption by searching an agent's prose or the names of uploaded files.
    task.classroom_candidates = [
        {"hint":i, "deck":task.sources.get(key,{}).get("name",key), "page":p, "title":title}
        for i,(key,p,_,_,_,_,title) in enumerate(candidates[:4],1)
    ]
    return ("\n"+SIGNAL_RULE+"以下仅为已匹配本章的提示数据[课件,页,权重,匹配置信度,讲授秒数,强调次数,已有精讲标题]，"
            "不作新出处，未读原件不可引用。\n"
            +json.dumps(candidates[:4],ensure_ascii=False,separators=(",",":")))


def exam_receipt(task, decisions):
    """Make an auditable, private receipt. No new evidence enters the lecture."""
    candidates = getattr(task, "classroom_candidates", [])
    if not candidates:
        if decisions not in (None, []):
            raise ValueError("本轮没有课堂候选页，请勿填写课堂采用记录。")
        return ""
    if decisions is not None and (not isinstance(decisions, list) or len(decisions)>len(candidates)):
        raise ValueError("classroom_use 按候选页各填一次，未改变排序时传空数组。")
    adopted = {}
    for row in decisions or []:
        hint = row.get("hint") if isinstance(row, dict) else None
        part = row.get("section") if isinstance(row, dict) else None
        if (type(hint) is not int or hint in adopted or not 1<=hint<=len(candidates)
                or type(part) is not int or not 1<=part<=len(task.staged)):
            raise ValueError("请按 coach_sources 的 hint 和已通过的成稿序号 section 填写，均从 1 开始，不重复。")
        adopted[hint] = _plain(task.staged[part-1]["title"])[:70]
    def label(c):
        return _plain(str(c["deck"]))[:70] + f" 第{c['page']}页"
    decks = {c["deck"] for c in candidates}
    if len(decks)==1:
        pages = _plain(str(candidates[0]["deck"]))[:70]+" 第"+"、".join(str(c["page"]) for c in candidates)+"页"
    else:
        pages = "、".join(map(label, candidates))
    result = "课堂候选已提供给子代理（"+pages+"）。"
    if decisions is None:
        return result+"未报告是否调整了排序，请勿推断已采用或未提供。"
    if not adopted:
        return result+"子代理报告未据此改变排序。"
    return result+"子代理报告同级优先的考点为"+"；".join(
        label(candidates[n-1])+" → "+title for n,title in adopted.items())+"。"
