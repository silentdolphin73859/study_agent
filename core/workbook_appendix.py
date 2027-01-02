"""Recover printed answer keys headed by a chapter number inside an appendix page.

Only exact, unbroken chapter/section/number sequences can produce a pair. The
source OCR is never corrected, rewritten or guessed. Multi-page spans retain
physical provenance; unsupported material is left to the original review path.
"""
from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
import json
import re
import unicodedata

from . import coach_answer_span, coach_question_audit, textbook

_BANNER = re.compile(r"^(?:[·•\-]?\d{1,4})?(?:参考答案(?:及解析)?|习题答案|答案与解析)(?:[·•\-]?\d{1,4})?$")
_CHAPTER = re.compile(r"^第([零〇一二三四五六七八九十百\d]+)章(?:[^\d.·…]{1,30})?$")
_HEADING = re.compile(r"^([一二三四五六七八九十百\d]+)[、.](.{1,12}题)[:：]?$")
_ITEM = re.compile(r"^(\d{1,3})[.．、﹒](?!\d)\s*(.*)$")
_CHOICE = re.compile(r"(\d{1,3})[.、]([A-H]{1,8})")
_TEXT = {"简答题","问答题","论述题","名词解释题","思考题","计算题"}


def _compact(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC",s)).strip("[]【】*#")


def chapter_parts(text):
    """Keep separate runs within a page. Answer pages often have two chapters."""
    by_number = defaultdict(dict)
    number = None
    last = 0
    for p, page in sorted(text.items()):
        lines = page.splitlines()
        banner = any(_BANNER.fullmatch(_compact(s)) for s in lines[:4]+lines[-2:])
        if p != last+1 or not banner:
            number = None
        last = p
        if not banner:
            continue
        margins = coach_answer_span.answer_margins(lines)
        for i,line in enumerate(lines):
            s = _compact(line)
            if not s or i in margins or _BANNER.fullmatch(s):
                continue
            chapter = _CHAPTER.fullmatch(s)
            if chapter:
                number = textbook._cn_to_int(chapter[1])
                continue
            if number:
                by_number[number].setdefault(p,[]).append(line.strip())
    # A running header alone is insufficient. Look for a named section and
    # numbered answers inside each chapter before treating it as a candidate.
    return {n:parts for n,parts in by_number.items() if
            any(_HEADING.fullmatch(_compact(line)) for lines in parts.values() for line in lines)
            and any(_ITEM.match(line) or _ITEM.match(_compact(line)) for lines in parts.values() for line in lines)}


def _question_positions(text, questions):
    groups = defaultdict(list)
    current = None
    for page in sorted(questions):
        raw = text.get(page,"")
        offset = 0
        for line in raw.splitlines():
            compact = _compact(line)
            head = _HEADING.fullmatch(compact)
            if head:
                current = head.groups()
            elif current and (m := _ITEM.match(line.strip()) or _ITEM.match(compact)):
                pos = offset + len(coach_question_audit.normalize(m.string[:m.start(2)]))
                groups[current].append((int(m[1]),page,pos,_compact(m[2])))
            offset += len(coach_question_audit.normalize(line))
    return groups


def _answer_groups(parts, terminal):
    groups = defaultdict(list)
    current = None
    for page,lines in sorted(parts.items()):
        for line in lines:
            head = _HEADING.fullmatch(_compact(line))
            if head:
                current = head.groups()
            elif current:
                groups[current].append((page,line))
    parsed = {}
    for key,values in groups.items():
        answers = []
        if "选择" in key[1]:
            for p,line in values:
                s = _compact(line)
                matches = list(_CHOICE.finditer(s))
                if not matches or _CHOICE.sub("",s):
                    answers = []
                    break
                answers.extend((int(m[1]),m[2],p,p) for m in matches)
        elif key[1] in _TEXT:
            buffer = []
            no,start,end = None,None,None
            for p,line in values:
                # Read the printed number before compatibility folding. NFKC
                # turns 5.① into 5.1, indistinguishable from a decimal.
                m = _ITEM.match(line)
                if m:
                    if no is not None:
                        answers.append((no,"\n".join(buffer),start,end))
                    no,start = int(m[1]),p
                    buffer = [m[2]]
                elif no is None:
                    break
                else:
                    buffer.append(line)
                end=p
            else:
                if no and (terminal or key != next(reversed(groups))):
                    answers.append((no,"\n".join(buffer),start,end))
        if answers and all(s and not coach_answer_span.needs_image(s) for _,s,_,_ in answers):
            parsed[key]=answers
    return parsed


def pairs(index, chapter, question_pages):
    parts = chapter_parts(index.text).get(chapter)
    if not parts or index.unreadable.intersection(parts):
        return {}
    last = max(parts)
    # Never claim an unbounded final essay on a truncated excerpt.
    tail = index.text[last].splitlines()
    terminal = any((m:=_CHAPTER.fullmatch(_compact(l))) and textbook._cn_to_int(m[1])==chapter+1
                   for l in tail) or any((m:=_CHAPTER.fullmatch(_compact(l))) and textbook._cn_to_int(m[1])==chapter+1
                                          for l in index.text.get(last+1,"").splitlines()[:6])
    groups = _question_positions(index.text,set(question_pages)-set(parts))
    matches = {}
    for section,answers in _answer_groups(parts,terminal).items():
        questions = groups.get(section,[])
        expected = list(range(1,len(answers)+1))
        if not questions or [x[0] for x in answers] != expected or [x[0] for x in questions] != expected:
            continue
        for (n,page,pos,stem),(_,answer,start,end) in zip(questions,answers):
            if stem and len(stem)>=3:
                matches[(page,pos)] = dict(section=section[0]+"、"+section[1],number=n,stem=stem,
                                            answer=answer,start=start,end=end)
    return matches


def evidence(item, matches):
    anchor = tuple(item.get("coach_anchor") or [])
    hit = matches.get(anchor)
    if not hit or str(hit["number"]) != coach_question_audit.number_key(item.get("number")):
        return None
    stem = coach_question_audit.stem_key(item.get("stem"))
    orig = coach_question_audit.normalize(hit["stem"])
    if not stem or min(len(stem),len(orig))<3 or not (stem.startswith(orig) or orig.startswith(stem)):
        return None
    if "选择" in hit["section"]:
        options = item.get("options") or []
        if item.get("type") != "choice" or not options or not 2<=len(options)<=8:
            return None
        labels = [re.match(r"^([A-H])[\.、)．:：，,\s]",o.strip()) for o in options]
        if any(not m for m in labels) or [m[1] for m in labels]!=list("ABCDEFGH"[:len(options)]):
            return None
        if not set(hit["answer"])<=set("ABCDEFGH"[:len(options)]):
            return None
    elif item.get("type") == "choice":
        return None
    return hit



_OPTION = re.compile(r"^([A-H])[.．、,，:：)）]\s*(\S.*)$")
_SHARED = re.compile(r"^[(（](\d+)[~～—-](\d+)题共用(?:备选)?(?:答案|选项)[)）]$")


def verified_items(index, chapter, pages, matches):
    """Re-use literal lines only inside fully numbered, bounded sections.

    This is opt-in by inventory id. It does not infer missing labels, convert
    formulae, repair OCR or replace the normal source and coverage gates.
    """
    if not matches or index.unreadable.intersection(pages):
        return {}
    sections = []
    current = None
    for page in sorted(pages):
        offset = 0
        for i, raw in enumerate(index.text.get(page, '').splitlines()):
            line = raw.strip()
            value = _compact(line)
            pos = offset
            offset += len(coach_question_audit.normalize(line))
            if not value:
                continue
            if i < 3 and (value.isdigit() or re.fullmatch(r"第[零〇一二三四五六七八九十百\d]+篇.{1,26}",value)
                         or ((h:=_CHAPTER.fullmatch(value)) and textbook._cn_to_int(h[1])==chapter)):
                continue
            head = _HEADING.fullmatch(value)
            if head:
                if current:
                    sections.append(current)
                current = (head[1]+'、'+head[2], []) if ('选择' in head[2] or head[2] in _TEXT) else None
            elif current:
                current[1].append((page, pos, line))

    # An author signature is only treated as the end of a question section
    # when the very next page starts the next printed chapter.
    after = index.text.get(max(pages)+1,"").strip().splitlines() if pages else []
    next_section = next((_CHAPTER.fullmatch(_compact(l)) for l in after[:3]
                         if _CHAPTER.fullmatch(_compact(l))),None)
    if (current and current[1] and "选择" not in current[0] and next_section and
            textbook._cn_to_int(next_section[1])==chapter+1 and
            re.fullmatch(r"[(（][\u3400-\u9fff]{2,5}[)）]",current[1][-1][2])):
        sections.append((current[0],current[1][:-1]))

    def parse(section, rows):
        expected = {v["number"]:key for key,v in matches.items() if v["section"] == section}
        if not expected:
            return {}
        found = {}
        if "选择" not in section:
            names = {"问答题":"short", "简答题":"short", "名词解释题":"definition",
                     "论述题":"written","计算题":"calculation","思考题":"short"}
            kind = names.get(section.partition("、")[2])
            if not kind or len(rows)!=len(expected):
                return {}
            for number,(page,pos,line) in enumerate(rows,1):
                m=re.fullmatch(r"(\d{1,3})[.．、]\s*(\S.*[？。?])",line)
                if (not m or int(m[1])!=number or coach_answer_span.needs_image(line)
                        or re.search(r"见图|如图|下图|图示|下表|见表|如下表",line)):
                    return {}
                anchor=(page,pos+len(coach_question_audit.normalize(line[:m.start(2)])))
                if expected.get(number)!=anchor:
                    return {}
                found[anchor]=dict(start=page,end=page,stem=m[2],number=str(number),type=kind,options=[])
            return found
        idx = 0
        def options():
            nonlocal idx
            opts = {}
            while idx<len(rows) and (m:=_OPTION.fullmatch(rows[idx][2])):
                if m[1] in opts:
                    return []
                opts[m[1]]=rows[idx][2]
                idx+=1
            labels = sorted(opts)
            if not 3<=len(opts)<=8 or labels!=list("ABCDEFGH"[:len(opts)]):
                return []
            return [opts[k] for k in labels]

        while idx<len(rows):
            start = rows[idx][0]
            shared = _SHARED.fullmatch(_compact(rows[idx][2]))
            if shared:
                first,last = map(int,shared.groups())
                if first!=len(found)+1 or not first<last<=len(expected):
                    return {}
                idx+=1
                opts = options()
                if not opts:
                    return {}
            else:
                first = last = len(found)+1
            for number in range(first,last+1):
                if idx>=len(rows):
                    return {}
                page, pos, line = rows[idx]
                m=re.fullmatch(r"(\d{1,3})[.．、]\s*(\S.*)",line)
                if not m or int(m[1])!=number:
                    return {}
                anchor=(page,pos+len(coach_question_audit.normalize(line[:m.start(2)])))
                if expected.get(number)!=anchor:
                    return {}
                idx+=1
                if not shared:
                    opts=options()
                end=rows[idx-1][0]
                if (not opts or end-start>2 or not all(p in pages for p in range(start,end+1))
                        or coach_answer_span.needs_image(' '.join([m[2],*opts]))
                        or any(re.search(r'如图|见图|图示|见表|如下表|下图|下表|\[(?:此处|原图|原表)',s)
                               for s in [m[2],*opts])):
                    return {}
                item=dict(start=start,end=end,stem=m[2],number=str(number),type="choice",options=opts)
                if not evidence(dict(item,coach_anchor=anchor),matches):
                    return {}
                found[anchor] = item
        # Reject a partial group. Ambiguous sections go to the normal reader.
        lengths={len(q["options"]) for q in found.values()}
        return found if len(found)==len(expected) and len(lengths)==1 else {}
    out={}
    for section,rows in sections:
        out.update(parse(section,rows))
    return out


def symbol_warnings(item):
    """Advise comparing the printed page. Do not recover unobservable indices by guessing."""
    labels = []
    options = item.get("options") or []
    values = []
    for opt in options:
        if isinstance(opt, str):
            # Deliberately preserve +/−, case, coefficients, sub/superscripts and punctuation.
            v = re.sub(r"^\s*[A-HＡ-Ｈ][.．、:：,，)）\s]+", "", opt).strip()
            v = re.sub(r"\s+", "", v)
            if v:
                values.append(v)
    if len(set(values)) != len(values):
        labels.append("不同选项识别后相同，可能漏了区分符号")
    if item.get("coach_extracted") or item.get("coach_anchor") or item.get("fidelity"):
        text = "\n".join([str(item.get("stem") or ""), *values, str(item.get("answer") or "")])
        if re.search(r"(?<![A-Za-z])(?:Na|Ca|K|Mg|Cl|NH4|HCO3)\d?[＊*](?!\*|[A-Za-z0-9])"
                     r"|[αβγδ][izlI:;,，；](?=受体|介导|阻断|激动)|(?:AT|β|α)[,，;；](?=受体)"
                     r"|\ufffd|[□�]{2,}", text):
            labels.append("部分文字或上下标可能识别有误")
    return labels


def warn_pasted_answer(items):
    """Flag an already stored concatenation in the view only. Do not edit a saved answer.

    A number at the start of a paragraph is not sufficient. Require matching
    source, version, chapter, next number, a shared answer page and the entire
    other answer as an exact suffix (modulo whitespace).
    """
    grouped = defaultdict(list)
    for item in items:
        if not item.get("coach_extracted") or item.get("type") not in ("short","written"):
            continue
        number, refs = str(item.get("number", "")), item.get("coach_answer_refs")
        if not re.fullmatch(r"[1-9][0-9]{0,2}",number) or not isinstance(refs,list) or len(refs)!=1:
            continue
        ref = refs[0]
        if not isinstance(ref,dict) or not all(isinstance(ref.get(k),str) and ref[k] for k in ("file","version")):
            continue
        start, end = ref.get("start"), ref.get("end")
        if type(start) is not int or type(end) is not int or not 0 < start <= end:
            continue
        raw = item.get("answer")
        if not isinstance(raw,str) or len(raw)<40:
            continue
        text = re.sub(r"\s+","",raw)
        if len(text)<40:
            continue
        key=(item.get("doc_id"),item.get("chapter"),ref["file"],ref["version"])
        grouped[key,int(number),start].append((item,text,end))
    for (key,n,_start),batch in grouped.items():
        for item,text,end in batch:
            for _,tail,_ in grouped.get((key,n+1,end),()):
                if len(text)-len(tail)<18 or not text.endswith(tail):
                    continue
                if not re.search(r"(?<!\d)"+str(n+1)+r"[.．、]$",text[:-len(tail)]):
                    continue
                reason = f"本题答案末尾含下一题（第 {n+1} 题）的完整答案，请核对答案原页"
                flags = item.get("source_alerts")
                if not isinstance(flags,list):
                    flags = []
                if reason not in flags:
                    item["source_alerts"] = [*flags,reason]
                item["answer_overlap"] = True
                break


def printed_choices(text):
    """Index explicit multi/single headings, never infer type from the answer."""
    out, section, last = {}, None, 0
    for page, body in sorted(text.items()):
        if page != last+1:
            section = None
        last = page
        offset=0
        for line in body.splitlines():
            s=_compact(line)
            head=_HEADING.fullmatch(s)
            if head:
                section=(head[1]+"、"+head[2]) if head[2] in (
                    "单项选择题","单一选择题","最佳选择题","配伍选择题","多项选择题","多重选择题","单选题","多选题") else None
            elif section and (m:=_ITEM.match(s)) and len(m[2])>=4:
                pos=offset+len(coach_question_audit.normalize(s[:m.start(2)]))
                out[page,pos]=(section,int(m[1]),coach_question_audit.normalize(m[2]))
            elif _BANNER.fullmatch(s) or re.fullmatch(r"第[零〇一二三四五六七八九十百\d]+章",s):
                section=None
            offset+=len(coach_question_audit.normalize(line))
    return out


def printed_choice(item, mapping):
    pos = item.get("coach_anchor")
    if (not isinstance(pos,(list,tuple)) or len(pos)!=2 or any(type(v) is not int for v in pos)
            or item.get("type")!="choice"):
        return ""
    hit=mapping.get(tuple(pos))
    if not hit or coach_question_audit.number_key(item.get("number"))!=str(hit[1]):
        return ""
    stem=coach_question_audit.stem_key(item.get("stem"))
    if stem!=hit[2]:
        return ""
    return hit[0]


@lru_cache(maxsize=6)
def _cached_choices(path, signature):
    if signature[0]>48*1024*1024:
        return {}
    entries=json.loads(path.read_bytes())
    return printed_choices({int(k):v for k,v in entries.items() if isinstance(v,str)})


def cached_choices(digest):
    """Old questions can use a matching *existing* sidecar without triggering OCR."""
    if not isinstance(digest,str) or not re.fullmatch("[0-9a-f]{64}",digest):
        return {}
    from . import config, pdf_fidelity
    path=pdf_fidelity._cache()/"coach-page-text-v1"/f"{digest}-{config.OCR_DPI}.json"
    try:
        st=path.stat()
        return _cached_choices(path,(st.st_size,st.st_mtime_ns))
    except (OSError,TypeError,ValueError,AttributeError):
        return {}
