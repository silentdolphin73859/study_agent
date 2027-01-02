"""Conservative local alignment of timed speech to actual slide text.

The output is evidence of matching speech, not an estimate of literal time on
screen or exam probability. No text from a recording is sent to the model.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
import math
import re
import unicodedata


_POLICY = "anchors-v3"
_IGNORED = set(("我们 他们 你们 或者 药物 临床 作用 可以 进行 这个 那个 本身 大家 里面 一个 一定 介绍 举例 患者 出现 有的 "
                "情况 影响 比较 部分 学习 应用 原因 可能 产生 时候 一般 这类 相关 感觉 概念 使用 用于 效果 注意 叫做 这里 "
                "什么 个是 如果 来说 所以 比如 因为 其他 这样 知道 然后 看到 通过 各种 为什么 对不对 怎么 意思 反应 发展 "
                "原来 还是 全部 常见 一点 功能 特点 主要 重要 不同 具有 原理 体内 方式 对于 治疗 方面 医学 药理 药理学").split())
_POS = re.compile(r"会考|必考|必记|掌握|常考|要记[住得]|记一下|要分清|记清|考试.{0,6}(?:考|出|重点)|最重要|要注意|关键是|容易[错混]|特别重要|(?:考题|题目).{0,9}(?:容易出|常出)|这(?:里|个).{0,3}要问的")
_NEG = re.compile(r"不考|不出题|不列入|不容易出|(?:不[用会要]|无需|不作|不会|不需要|不太|不是|了解就|不作为|不必).{0,5}(?:考|记|背|掌握|重要|重点|行|可以)|略过|跳过|仅供了解|听听就")
_ADMIN = re.compile(r"点名|出勤|签到|考勤|还有谁没|下课休息|听得见|听得清|课代表|助教|放假|交作业|考试时间|请假")
_TERM = re.compile(r"[\u4e00-\u9fff]{2,}|[a-z]{3,}[0-9]*")
_MAP = (("阿尔法","阿尔法"),("贝塔","贝塔"),("α","阿尔法"),("β","贝塔"),("γ","伽马"),("δ","德尔塔"))


def _terms(value):
    text = unicodedata.normalize("NFKC", value or "").lower()
    for a,b in _MAP:
        if a!=b:
            text=text.replace(a,b)
    for raw in _TERM.findall(text):
        if len(raw) < 2:
            continue
        if "a" <= raw[0] <= "z":
            if len(raw) <= 24 and raw not in ("www", "http", "https", "the", "and", "with"):
                yield raw
            continue
        for n in range(2, min(5, len(raw)) + 1):
            for i in range(len(raw)-n+1):
                token=raw[i:i+n]
                if token not in _IGNORED and not any(c in token for c in "的啊吧吗呢哦呃呀啦嗯了"):
                    yield token


@lru_cache(maxsize=32000)
def _sound(token):
    from pypinyin import lazy_pinyin
    return "-".join(lazy_pinyin(token))


def _strength(token, count, total):
    specificity = min(1., math.log((total+2)/(1+count))/3.2)
    return (1. if len(token)==2 else min(4.0, .95*len(token)-.4))*max(.12,specificity)


def _independent(items):
    kept=[]
    for term,weight in sorted(items.items(),key=lambda x:(-x[1],-len(x[0]),x[0])):
        # Substrings and shifted windows of one phrase are just one anchor.
        if any(term in k or k in term or any(
                k[:n] == term[-n:] or k[-n:] == term[:n]
                for n in range(2, min(len(k), len(term)))) for k, _ in kept):
            continue
        kept.append((term,weight))
        if len(kept)>=6:
            break
    return kept


class SlideIndex:
    def __init__(self, decks, phonetic=False):
        self.postings=defaultdict(list)
        self.phonetic=phonetic
        self.homophones=defaultdict(set)
        self.pages={}
        self.weights={}
        self.total=0
        for deck,pages in sorted(decks.items()):
            for number,text in pages.items():
                page=(str(deck),int(number))
                terms=set(_terms(text[:4000]))
                if not terms:
                    continue
                self.pages[page]=text
                self.total+=1
                for token in terms:
                    self.postings[token].append(page)
        for token,pages in self.postings.items():
            w=_strength(token,len(pages),self.total)
            self.weights[token]=w
            if self.phonetic and len(token) in (3,4,5) and token[0]>"\u3400" and w>=1.3:
                self.homophones[_sound(token)].add(token)

    def _candidates(self,text):
        terms=set(_terms(text))
        matches=defaultdict(dict)
        for t in terms:
            if t in self.postings and self.weights[t]>.34:
                for page in self.postings[t]:
                    matches[page][t]=self.weights[t]
            if (self.phonetic and 3<=len(t)<=5 and t[0]>"\u3400" and t not in self.postings):
                opts=self.homophones.get(_sound(t),())
                if len(opts)==1:
                    word=next(iter(opts))
                    if word in terms or len(set(word)&set(t)) < 2:
                        continue
                    for page in self.postings[word]:
                        matches[page][word]=self.weights[word]*.60
        ranked=[]
        for page,hits in matches.items():
            if len(hits)<2:
                continue
            evidence=_independent(hits)
            direct=sum(1 for term,w in evidence if term in terms)
            if len(evidence)<2 or not direct:
                continue
            # Keyword overlap increases with page density. Penalize long text dumps.
            strength=sum(w for t,w in evidence) / (max(1,len(self.pages[page])/160)**.32)
            ranked.append((round(strength,5),page,[t for t,w in evidence],direct))
        return sorted(ranked,key=lambda r:(-r[0],r[1]))[:12]

    def align(self, transcript):
        if not transcript.get("complete"):
            raise ValueError("转写尚未完成")
        segments=transcript.get("segments",[])
        allowed=float(transcript["duration"])
        if not self.pages or not segments or not math.isfinite(allowed) or not 0<allowed<=8*3600:
            raise ValueError("没有可核对的课件文字或有效录音。")
        cands=[]
        previous=0.
        rows=[]
        for s in segments:
            text=str(s.get("text",""))[:1600]
            start,end=float(s["start"]),float(s["end"])
            if not previous-.05<=start<end<=allowed+.25:
                raise ValueError("录音时间轴重叠或超出范围。")
            previous=end
            voiced=max(0.,min(float(s.get("speech",end-start)),end-start))
            row={"start":start,"end":end,"speech":round(voiced,2),"excluded":False}
            if _ADMIN.search(text) or len(text)<9 or voiced<1.:
                row["reason"]="听写过短或课堂事务"
                candidates=[]
            elif _NEG.search(text):
                row.update(excluded=True,reason="老师提示略读或否定强调")
                candidates=[]
            else:
                candidates=self._candidates(text)
                row["emphasis"]=int(bool(_POS.search(text)))
            rows.append(row)
            cands.append(candidates)
        # Nearby anchors can break a tie. They never create evidence for a silent
        # page, and a lecturer can skip pages or return to a previous section.
        for i,choices in enumerate(cands):
            row=rows[i]
            if not choices:
                row.setdefault("reason","没有独立锚点")
                continue
            local=[]
            for raw,page,terms,direct in choices:
                support=0.
                for j in (i-2,i-1,i+1,i+2):
                    if 0<=j<len(cands) and cands[j] and abs(rows[j]["start"]-row["start"])<60:
                        top=cands[j][0]
                        if top[0]>=2.8 and top[1][0]==page[0] and abs(top[1][1]-page[1])<=2:
                            support+=.65 if abs(i-j)==1 else .35
                local.append((raw+min(1.30,support),raw,page,terms,direct,support))
            local.sort(key=lambda x:(-x[0],x[2]))
            best,raw,(deck,pg),anchors,direct,neighbor=local[0]
            second=local[1][0] if len(local)>1 else 0.
            margin=(best-second)/max(best,.01)
            confidence=min(.96,.24+.071*min(5.8,raw)+.22*min(.85,margin)+.075*min(3,direct)+.06*min(neighbor,1.3))
            row["strength"]=round(raw,2)
            if raw<2.4 or confidence<.70 or margin<.12 or (len(anchors)==2 and raw<3.75 and neighbor<.6):
                row["reason"]="词项少或多个页面相近"
                continue
            row.update(file=deck,page=pg,anchors=anchors,confidence=round(confidence,3))
        # Treat nearby page evidence as a check, not a forward-only assumption.
        # Require a local cluster with more than one real slide. This rejects
        # isolated jumps across similar sections and single-page false starts.
        linked = []
        for i, r in enumerate(rows):
            if "file" not in r:
                continue
            around = [other for other in rows[max(0, i-12):i+13]
                      if other is not r and other.get("file") == r["file"]
                      and abs(other["start"] - r["start"]) <= 156]
            nearby = [other for other in around if abs(other["page"] - r["page"]) <= 4]
            local = [other for other in nearby if abs(other["start"] - r["start"]) <= 97]
            close = [other for other in local if abs(other["page"] - r["page"]) <= 2]
            if (close and len(nearby) >= 2 and len(nearby)*2 >= len(around)
                    and any(other["page"] != r["page"] for other in nearby)):
                linked.append(i)
        # Recheck against the *surviving* neighbours. A lexical coincidence
        # inside a rejected jump must not retain a disconnected singleton.
        kept = set(linked)
        linked = {i for i in kept if any(
            j in kept and j != i and rows[j]["file"] == rows[i]["file"]
            and abs(rows[j]["start"]-rows[i]["start"])<=156
            and abs(rows[j]["page"]-rows[i]["page"])<=4
            for j in range(max(0,i-12), min(len(rows),i+13)))}
        for i,r in enumerate(rows):
            if "file" in r and i not in linked:
                for key in ("file","page","confidence","anchors"):
                    r.pop(key, None)
                r["reason"] = "前后主题不连续，暂不计入"
        # A long recording requires repeated evidence on the same deck.
        # Uncertain sessions must not affect subsequent learning tasks.
        voiced_seconds = sum(r["speech"] for r in rows)
        by_deck=defaultdict(list)
        for r in rows:
            if "file" in r:by_deck[r["file"]].append(r)
        for deck,found in by_deck.items():
            if (len(found) < (6 if allowed > 900 else 3) or len({r["page"] for r in found}) < 2 or
                    sum(r["speech"] for r in found) < max(20, min(240, voiced_seconds * .10))):
                for r in found:
                    for key in ("file","page","confidence","anchors"):r.pop(key,None)
                    r["reason"]="整份录音缺少同课件的交叉证据"
        evidence=[r for r in rows if "file" in r]
        return dict(policy=_POLICY,duration=allowed,matched=round(sum(r['speech'] for r in evidence),2),
                    count=len(evidence),segments=len(segments),rows=rows)


def aggregate(rows):
    """Bound the influence of time, do not multiply full time across matching slides."""
    groups=defaultdict(list)
    for item in rows:
        if item.get("page") and item.get("confidence",0)>=.70:
            groups[int(item["page"])].append(item)
    result={}
    for page,entries in sorted(groups.items()):
        seconds=sum(e["speech"] for e in entries)
        if seconds<2:
            continue
        confidence=sum(e["confidence"]*e["speech"] for e in entries)/seconds
        emphasis=sum(min(1,int(e.get("emphasis",0))) for e in entries)
        visits=1
        for a,b in zip(entries,entries[1:]):
            if a.get("recording")!=b.get("recording") or b["start"]-a["end"]>=75:
                visits+=1
        # 90 seconds saturates the time feature. Explicit emphasis and spaced
        # revisits add positive evidence, absence never subtracts from a page.
        duration=math.log1p(min(90,seconds)/10)/math.log(10)
        score=confidence*(.65*duration+.23*min(1,emphasis)+.12*min(1,(visits-1)/2))
        result[page]={"score":round(min(1,score),3),"confidence":round(confidence,3),
                      "seconds":round(seconds,2),"emphasis":emphasis}
    return result
