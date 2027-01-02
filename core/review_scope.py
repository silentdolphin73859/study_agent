"""Select evidence for short fill-in reviews without rewriting lecture points."""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import PureWindowsPath
from threading import RLock
import hashlib
import logging
import math
import re
import unicodedata

LIMITS = (8, 12, 20, 0)  # Zero means every eligible point.
DEFAULT_LIMIT = 12
_POLICY = "focus-1"
_NAV = re.compile(r"封面|目录|标题页|过渡页|致谢|参考文献|本章要求|学习目标|本章目标|课程目标|课程内容|学习路线|"
                  r"复习导航|开篇|章节总纲|全章结构|课程安排|教学大纲|考核方式|掌握要点|本章小结|章节小结|"
                  r"全章路线|章首页|结束页|谢谢|^\s*(?:contents|outline|agenda|references)\b", re.I)
_PURE_NAV = re.compile(r"^(?:第\s*[\d一二三四五六七八九十]+\s*章)?\s*(?:目录|致谢|参考文献|章?首页|谢谢)|"
                       r"全章结构[（(]分类|全章路线|章节总纲|纯目录")
_BACKGROUND = re.compile(r"背景(?:介绍|知识|资料)?|小知识|发展(?:简?史|概况)|发现史|人物生平|历史沿革|诺贝尔|"
                         r"产业现状|市场(?:规模|份额|销售)|流行病学调查|患病率上升|在全世界快速蔓延|耐药菌株的现状|"
                         r"(?:获奖|上市|发现|发明)年份|历史回顾|疾病负担|\b(?:history of|market share|nobel prize)\b", re.I)
_EXAMPLE = re.compile(r"例题|例\s*\d+\s*[-－.]\s*\d+|(?:^|[^\u4e00-\u9fff])例\s*(?:[\d一二三四五六七八九十]+|[：:])|"
                      r"病例|案例|实例引入|习题|练一练|练习题|思考题|讨论题|课后作业|题干与|"
                      r"\b(?:worked example|case study|exercise)\b", re.I)
_SUBSTANTIVE = re.compile(r"机制|机理|作用|定义|概念|判据|分级|阈值|诊断|判定|适用|条件|禁忌|适应[证症]|"
                          r"不良反应|分代|分类|分型|特征|区别|鉴别|比较|联系|因果|原理|关系|推导|定律|"
                          r"公式|特点|规律|应用|结构|靶点|通路|计算方法|求解方法|构效|药效团|临床意义|"
                          r"\b(?:definition|mechanism|principle|classification|contraindication)\b", re.I)
_METHOD = re.compile(r"为什么|为何|表示|表明|意味着|导致|因而|所以|反之|前提|反映|成正比|成反比|"
                     r"决定|取决于|区别|关系|思路|步骤|判据|分析法|残数法|计算法|回归|代入|反推|"
                     r"识别|关键是|只要|只有|越.{1,15}越|判断|解法|陷阱|误区|含义|比较|不变|影响")
_PLACEHOLDER = re.compile(r"纯图(?:片)?(?:页)?|图片页|图片占位|空白页|内容缺失|无法辨认|未能识别|识别失败|"
                          r"缺少原图|无(?:可用)?(?:文字|文本)|只含图片|仅有图片|待人工确认|仅供展示|"
                          r"\[(?:图片|图表|表格|公式)\]|\b(?:image only|ocr failed)\b", re.I)
_STAT = re.compile(r"市场(?:销售|份额|规模)|销售额|亿美元|上市时间|首次上市|患病率|发病率|罹患率|"
                   r"淘汰率|调查年份|人口基数|疾病负担|诺贝尔|发布年份|获奖年份|检出率|调查数据|监测数据")
_UNANSWERABLE = re.compile(r"(?:如|见|参照|依据|根据|结合|观察)(?:下|上|右|左)?(?:图|表)(?=[\d一二三四五六七八九十\s、，。：:中示所]|$)|"
                           r"(?:此|下|上|左|右|该|本)(?:图|表)(?:中|示|所|可|的)|(?:见|根据|结合|阅读)(?:上文|下文|前文|前页|原文|材料|给出的图)|"
                           r"(?:结构图|示意图|图像|图示|图表|插图|原表|原图|柱状图|扇形图)(?:中|上|里|的标注)|"
                           r"按(?:课件|PPT)的.{0,12}(?:图|表)|图中标|红圈|圈出|蓝框|红框|箭头所指|阴影处|"
                           r"上图|下图|左图|右图|上表|下表|"
                           r"^(?:图|表)\s*\d|(?:第\s*\d+\s*页|第\s*\d+\s*题|题号|页码|页脚|课件中|本页|上页|该页|本题|上述案例|此例|该例|例题中)|"
                           r"(?:课件|PPT|讲义|教材)(?:里|上|中|第)|例\s*\d+\s*[-－.]\s*\d+|原题(?:中|的)|(?:第几|哪一)页", re.I)
_TRIVIA = re.compile(r"授课老师|授课教师|任课教师|主讲人|课件标题|授课日期|第几章|共分为?几章|目录顺序|"
                     r"(?:作者|老师|教材|课件|本节课)(?:是谁|的姓名|中提到)|(?:哪|几)年(?:上市|发现|发明|获奖)|"
                     r"诺贝尔.{0,12}(?:年|奖)|全球.{0,10}(?:销售|市场)|市场占有率|例题(?:所给|给出|中的|数据)|"
                     r"(?:病例|案例)(?:中|里|所给|的患者)|原始(?:剂量|数值|样本数|数据)")
_HEADING = re.compile(r"^\s*(?:课件\s*)?第\s*\d+\s*页\s*[：:、｜|·\-]?\s*")
_PAGE_CITE = re.compile(r"(?:课件|幻灯片|PPT)\s*第?\s*(\d{1,4})(?:\s*[-–—~～至]\s*(\d{1,4}))?\s*[页张]", re.I)
_CORE_NUMBER = re.compile(r"诊断|判定标准|定义|标准值|分级|阈值|正常范围|临界值|治疗窗|半衰期公式|"
                          r"通式|公式常数|玻尔兹曼|化学计量|结构位点|药效团|治疗剂量范围|剂量上限|最大推荐剂量")
_NUMERIC = re.compile(r"(?:[-+]?\d+(?:\.\d+)?(?:[/~～–—\-]\d+(?:\.\d+)?)?|[一二三四五六七八九十百千万两零点]+)"
                      r"(?:%|％|倍|年|月|日|例|岁|个|次|人|小时|分钟|毫克|毫升|万元|亿?美元|[μµumk]?[gl]|"
                      r"[μµumk]?g/[ldk]g?|mmhg|h|min|小时/次|页|章|分)?$", re.I)


def cited_pages(body):
    """Only explicit courseware references count. Textbook pagination is independent."""
    pages = set()
    for match in _PAGE_CITE.finditer(body or ""):
        start = int(match[1])
        end = int(match[2] or match[1])
        if 0 < start <= end <= start + 10:
            pages.update(range(start, end + 1))
    return pages


def _mode(point):
    """Filter unusable evidence before ranking. Never use a recording to bypass exclusions."""
    title = _HEADING.sub("", str(point.get("title") or "")).strip()
    body = str(point.get("body") or "").strip()
    text = re.sub(r"!\[[^\]]*]\([^)]*\)|<[^>\n]{1,80}>", "", body)
    chars = re.findall(r"[\u3400-\u9fffA-Za-z0-9]", text)
    concept = bool(_SUBSTANTIVE.search(title))
    if len(chars) < 5 or (_PLACEHOLDER.search(title + text[:120])
                           and not (_SUBSTANTIVE.search(text) or _METHOD.search(text))):
        return "", "insufficient"
    if (re.search(r"掌握要点|复习导航|复习要点", title) and len(chars) >= 100
            and len(set(_SUBSTANTIVE.findall(text))) >= 3):
        return "mixed", ""
    if (_PURE_NAV.search(title) or (_NAV.search(title) and not concept)
            or re.match(r"本页是(?:一个)?(?:新的)?(?:章节标题|章节封面)", text)):
        return "", "navigation"
    if _BACKGROUND.search(title) and not concept:
        return "", "background"
    if _STAT.search(text[:220]) and not (concept or _METHOD.search(text) or _SUBSTANTIVE.search(text)):
        return "", "background"
    if _EXAMPLE.search(title) or re.search(r"题面[：:]|例题[：:]|本例中|题目给出|已知某|病例[：:]", text[:180]):
        if not (_SUBSTANTIVE.search(text) or _METHOD.search(text)):
            return "", "case_only"
        return "method", ""
    if _NAV.search(title) or _BACKGROUND.search(title) or _STAT.search(title):
        return "mixed", ""
    return "concept", ""


_VISUAL = re.compile(r"结构式表|图解|结构图|路线图|模式图|原理图|图示|示意图|图中|图上标|箭头标|"
                     r"图表|对照表|参数表|数据表|比较表|取代基表|图谱|折线图|散点图|柱状图|"
                     r"(?:^|[\s：:·])(?:图|表)\s*\d|(?:本页|这页)(?:是|为|给出).{0,18}[图表][（：:]")
_TABLE = re.compile(r"(?im)^[ \t]*\|[^\n]*\|[ \t]*$|^[ \t]*:?-+[ \t]*\|[ \t|:\-]*$|<table\b")
_UNCERTAIN = re.compile(r"推断|推导|推理|推测|推演|拓展解释|延伸解释|猜测|大概|似乎|猜想|有待核实|"
                        r"尚未证实|据此推|合理推|个人理解|尚不明确|未展开|未说明|未指明|仅供参考|"
                        r"公式乱码|识别错误|图上|图中|示意图|表中|原表|表格|如图|图示|箭头|划线|高亮|圈出|"
                        r"旁注|口头补充|文献推测|缺图|缺表|原图")
_COMPARE = re.compile(r"相比|比较|差别|区别|不同点|差异|多了|少了|高于|低于|强于|弱于|更(?:强|弱|快|慢|高|低)|"
                      r"第?\s*\d+\s*位(?:上)?(?:的|多|少|去|加|取|是|为)|比.{1,25}(?:强|弱|快|慢|高|低)")
_RELATION = re.compile(r"属于|是指|是由|称为|称作|统称|又称|均有|均为|具有|阻止|抑制|致使|加快|降低|升高|"
                       r"使.{1,22}(?:下降|升高|增加|减少|增强|减弱|消失)|通过|作用于|引起|导致|分为|"
                       r"取决于|决定|介导|激活|促进|结合|表现为|影响|拮抗|发生|形成|等于|转化为|"
                       r"阻断|分布于|增加|减少|催化|取代|产生|变成|获得|无关|成正比|成反比|由.{1,30}(?:构成|组成)|"
                       r"适用原则|的本质|酶促反应|当.{1,16}处理|类为|类是|抗菌谱|半衰期|定律|正相关|负相关|"
                       r"(?:药物|方法|药理|作用|机制|特点|主要|原因|目的|条件|原则|区别|特征|基本).{0,10}是")


def _safe_prose(body):
    """Drop tables, marked guesses and figure interpretations including their following lists."""
    plain = re.sub(r"(?is)<table\b.*?(?:</table>|$)|!\[[^\]]*]\([^)]*\)", "", body)
    plain = re.sub(r"(?m)^[ \t]*[-*•][ \t]+|^[ \t]*\d+[.、)）][ \t]*", "", plain.replace("**", ""))
    plain = re.sub(r"[（(](?:教材|课件|PPT|幻灯片|本页|参见|参阅|见教材|见课件)[^()（）\n]{0,80}[）)]", "", plain)
    in_guess = False
    for line in plain.splitlines():
        line = line.strip()
        if not line:
            in_guess = False
            continue
        if line.startswith("#") or re.search(r"^(?:读[图表]|由[图表]推|推[理导演测断]|从图|从表|拓展解释)", line):
            in_guess = bool(_UNCERTAIN.search(line) or re.search(r"读[图表]|由[图表]推|从图|从表", line))
        if in_guess or line.startswith(("#", "|", "$$", ">", "![")) or "|" in line:
            continue
        if re.search(r"推[理导演测断]|拓展解释|尚未证实|猜测", line):
            continue
        yield line


_LEAD_HEADING = re.compile(r"^(?:(?:本页|这页)是[^：:，。]{1,30}的(?:基本)?定义(?:与通式)?|"
                           r"(?:本页|这页)的(?:核心)?结论[^：:。]{0,20}|定义与时机)[：:]\s*")
_LEAD_DEFINITION = re.compile(r"是含有.{1,30}的|[：:]\s*从.{1,16}到.{1,18}所需的时间$|"
                              r"(?:诱导|抑制)自身.{1,16}(?:从而|进而).{1,12}自身")


def _opening_claim(body):
    """Only reconsider prose before a diagram. Never accept a cell or a caption."""
    line = next((s.strip() for s in body.splitlines() if s.strip()), "")
    if line.startswith(("#", "|", "<", "![")):
        return []
    text = re.split(r"[。!?！？；;]", next(_safe_prose(line), ""), maxsplit=1)[0]
    if _UNCERTAIN.search(text) or re.search(r"若|当|只在|仅|假设|尚|条件|适用|不确定|[图表]", re.split("[：:]", text)[0]):
        return []
    return explicit_claims(_LEAD_HEADING.sub("", text), introduction=True)


def explicit_claims(body, *, introduction=False):
    """High-risk evidence is limited to short independent prose, never table cells or guesses."""
    claims = []
    for line in _safe_prose(body):
        for sentence in re.split(r"[。!?！？；;\n]", line):
            text = re.sub(r"^(?:本页要点|术语|机制|作用机制|要点|结论|明确结论|底部结论|原理|定义|概念|英文|吸收|分布|代谢)[：:]\s*", "", sentence).strip()
            quote = re.search(r"[“「]([^“”「」]{2,90}(?:适用原则|适用条件|判定标准)[：:][^“”「」]{5,80})[」”]", text)
            if quote:
                text = quote[1]
            if text.startswith("这是") and "：" in text:
                text = text[2:]
            if not 10 <= len(text) <= 150 or len(re.findall(r"[\u3400-\u9fff]", text)) < 7:
                continue
            if (not (_RELATION.search(text) or introduction and _LEAD_DEFINITION.search(text))
                    or _UNANSWERABLE.search(text) or _TRIVIA.search(text)
                    or _UNCERTAIN.search(text) or _STAT.search(text)
                    or _PLACEHOLDER.search(text) or _EXAMPLE.search(text)
                    or re.search(r"^(?:本页|这|其|它|上|下|所以|故|即|说明|由此|通过|引起|导致|属于|均|可见|其中|因为|也|而|前者|后者|图|表|经|广泛|服药时|食物会|绝大多数|另|对|相较|若|但|与之|因此|从而|此时|两者|从图|右边|左边|[*])|"
                                 r"课件|目录|上页|下页|老师|授课|红字|图像|本章|本节|本讲|教材|练习册|\d+\s*[章节页]|"
                                 r"追问|为何|为什么|如何|补全[：:]|[：:](?:其|它|该|这)|取代基表|[→←↑↓]|[：:]\s*$", text)):
                continue
            if re.fullmatch(r"[^，。；.]{2,14}差异较大", text):
                continue
            if text.count("$") % 2 or text.count("（") != text.count("）") or text.count("(") != text.count(")"):
                continue
            if text not in claims:
                claims.append(text)
            if len(claims) >= 6:
                return claims
    return claims


def _claim_hash(text):
    # Preserve Greek case, superscripts, signs and TeX. Ignore whitespace and final punctuation only.
    canonical = re.sub(r"\s", "", unicodedata.normalize("NFC", text)).rstrip("。.;；")
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


_THRESHOLD = re.compile(r"(?P<cond>不短于|不少于|不低于|不高于|不超过|至少|至多|不得少于|不得超过)"
                        r"\s*(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>min|h|分钟|小时|秒|毫克|毫升|mmhg|mg|ml|克|天)", re.I)
_MASTERY = re.compile(r"掌握要点|复习导航|复习要点")
_PDF_READ_LOCK = RLock()


def _pdf_version(path):
    stat = path.stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}"


@lru_cache(maxsize=4)
def _read_pages(path, version, numbers):
    """Use only the explicitly referenced pages, with native text blocks and no OCR/API."""
    import pymupdf
    result = {}
    with _PDF_READ_LOCK, pymupdf.open(path) as doc:
        for n in numbers:
            if 1 <= n <= len(doc):
                result[n] = [tuple(block[:5]) for block in doc[n-1].get_text("blocks")
                             if block[6] == 0 and 0 < len(block[4]) < 4000]
    return result if _pdf_version(path) == version else {}


def _reference_pages(course):
    """A handout may be a split PDF. Never apply its page number to another file."""
    from core import config
    root = config.RAW_DIR.resolve()
    groups, pages = {}, {}
    for point in course["points"].values():
        name, version = point.get("source_file", ""), point.get("source_version")
        page = point.get("slide_start")
        if (not version or not name.lower().endswith(".pdf") or not page or page != point.get("slide_end")
                or PureWindowsPath(name).anchor or ".." in PureWindowsPath(name).parts or ":" in name):
            continue
        if not (_VISUAL.search(point["title"] + "\n" + point["body"][:180])
                or _COMPARE.search(point["title"]) or _MASTERY.search(point["title"])
                or _THRESHOLD.search(_plain(point["body"]))):
            continue
        groups.setdefault((name, version), {})[point["point_id"]] = page
    for (name, version), requests in groups.items():
        try:
            path = (root / name).resolve()
            if not path.is_relative_to(root) or path.suffix.lower() != ".pdf" or _pdf_version(path) != version:
                continue
            result = _read_pages(path, version, tuple(sorted(set(requests.values()))))
            pages.update({k: result[n] for k,n in requests.items() if n in result})
        except Exception as error:
            logging.debug("无法核验原课件，保留精讲中明确的独立结论 (%s)", type(error).__name__)
    return pages


def _group_claim(blocks, body):
    """An explicit, corroborated category may be asked. Never ask for an arbitrary list member."""
    lecture = _plain(body)
    for *_, raw in blocks:
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        for index, line in enumerate(lines[:-2]):
            label = re.sub(r"^(?:\d+[.、)）]|\s)+", "", line).rstrip("：:")
            if (not re.fullmatch(r"[\w\-]{4,28}", label) or not re.search("类|常用|典型|代表", label)
                    or _plain(label) not in lecture or _NAV.search(label)):
                continue
            members = []
            for entry in lines[index + 1:]:
                match = re.fullmatch(r"[•·—\-]\s*([\w\-]{2,24})", entry)
                if not match:
                    break
                members.append(match[1])
            if 2 <= len(members) <= 8 and _plain("、".join(members)) in lecture:
                term = re.sub(r"^(?:常用|典型|代表性)", "", label)
                if len(term) >= 3 and not any(term in word for word in members):
                    return "、".join(members) + "均属于" + term, term
    return None


def _threshold_claim(blocks, title, body):
    """Require matching lecture row, units, exact source qualifier and unambiguous row alignment."""
    topic = _HEADING.sub("", title).strip()
    if not topic or not any(_plain(block[4]) == _plain(topic) for block in blocks):
        return None
    rows = [line.strip().strip("|").split("|") for line in body.splitlines() if line.strip().startswith("|")]
    for row in rows:
        if len(row) != 2:
            continue
        key, description = row[0].strip(" *"), _plain(row[1])
        if not re.fullmatch(r"[\w\-]{2,20}", key) or not _THRESHOLD.search(description):
            continue
        for left, top, _, bottom, text in blocks:
            aligned = [b for b in blocks if b[2] <= left and top <= (b[1] + b[3])/2 <= bottom]
            if len(aligned) != 1 or aligned[0][4].strip() != key:
                continue
            for part in re.split(r"[。；\n]", re.sub(r"([，,])\s*[•·\-]?\s*", r"\1", text)):
                clause = part.strip(" •·-")
                match = _THRESHOLD.search(clause)
                if (match and clause.count(match["number"]) == 1 and _plain(match[0]) in description
                        and re.search("如果|当|只要|若", clause)
                        and re.search("发生|风险|引起|导致|避免|降低|减少|增加", clause)
                        and all(_plain(x) in description for x in re.findall(r"\d+(?:\.\d+)?\s*[a-zA-Z]+", clause))
                        and not any(x in clause and x not in description for x in ("不会", "不能", "不得"))):
                    return f"{topic}（{key}）：{clause}", match["number"]
    return None


def _prefer_original(claims, blocks):
    """Use a matching intact source statement instead of copying a lecture transcription error."""
    if not claims or not blocks:
        return claims
    originals = []
    for *_, raw in blocks:
        text = re.sub(r"(?<=[\u3400-\u9fff，、）)])\s*\n\s*", "", raw.strip(" •·-\n"))
        originals.extend(explicit_claims(text))
    clean = []
    for claim in claims:
        scores = [(SequenceMatcher(None, _plain(claim), _plain(item), autojunk=False).ratio(), item)
                  for item in originals]
        similarity, candidate = max(scores, default=(0, ""))
        if similarity >= .78:
            markers = r"\d+(?:\.\d+)?|不|仅|无|未|阳性|阴性|禁|抑制|促进|升高|降低|增加|减少|增强|减弱"
            if re.findall(markers, candidate) != re.findall(markers, claim):
                continue
            clean.append(candidate)
        else:
            # Keep the main assertion. A trailing explanation referring to "the two"
            # in a diagram is not a condition or independent supporting evidence.
            clean.append(re.sub(r"（[^（）0-9]{0,18}(?:两[着者]之间|所示|见图)）$", "", claim))
    return list(dict.fromkeys(clean))


_INDEXED = re.compile(r"^\s*(?:[^：:。！？；\n]{1,26}[：:]\s*)?(?:[(（]\d{1,2}[)）]|[①-⑳])\s*")
_CLASS_GROUP = re.compile(r"分类总览|各类|(?:几|[二三四五六七八九十\d])类(?:药|方法|因素|途径|反应)|分为.{0,6}类")
_DIRECT_CAUSE = re.compile(r"(?:主要原因|原因|诱因|病因)\s*[：:]\s*(?:其)?(?:发生)?(?:主要)?与"
                           r"([^，。；;！？:\n（）]{3,20})有关")


def _remove_worked_numbers(text):
    """Embedded worked examples can occur inside ordinary concept pages."""
    kept = []
    for sentence in re.split(r"(?<=[。；\n])", text):
        sample = _plain(sentence)
        if (re.search(r"若|假设|例如|举例|如果|比如|代入|假定|设某|其一|算例", sample)
                and len(re.findall(r"\d+(?:\.\d+)?%", sample)) >= 2
                and not _CORE_NUMBER.search(sentence)):
            continue
        kept.append(sentence)
    return "".join(kept)


_CLINICAL_DIRECTIVE = re.compile(
    r"心室内注射|除颤器|(?:须|必须|应当)(?:同时)?(?:配合|给予).{0,28}(?:心脏|除颤|注射|人工呼吸|急救)|"
    r"禁忌(?:人群|患者|证[：:])|禁用于|患者禁用|必须有效的人工呼吸|心脏挤压|(?:抢救|急救)(?:时|中|措施|流程)|"
    r"(?:对|用于).{0,20}所致的心脏骤停|心脏骤停.{0,30}(?:停跳|给药|挤压|静脉|激起|除颤)"
)


def _without_directives(body):
    # A handout may reproduce historic clinical practice. A recalled instruction
    # must not be assessed as appropriate treatment. Retain independent mechanism text.
    return "\n".join(line for line in body.splitlines()
                     if not _CLINICAL_DIRECTIVE.search(line.replace("**", ""))).strip()


def prepare(point, blocks=()):
    # Extension paragraphs in imported lectures can contain unsupported generalisations.
    # Do not erase ordinary derivations, equations, or explanations of a stated principle.
    body = "\n\n".join(paragraph for paragraph in re.split(r"\n\s*\n", point["body"])
                       if not re.search(r"拓展解释|延伸解释|非本课件原文|文献推测|猜想|猜测|有待核实|推测[）)]", paragraph)).strip()
    title = point["title"]
    body = _without_directives(_remove_worked_numbers(body))
    mode, reason = _mode(dict(point, body=body))
    if not mode:
        return None, reason
    accepted = dict(point, body=body, review_mode=mode)
    if _CLASS_GROUP.search(title):
        accepted["question_focus"] = "classification"
    cause = _DIRECT_CAUSE.search(body.replace("**", ""))
    if cause and mode == "concept":
        accepted.update(question_focus="cause", cause_term=cause[1])
    visual = bool(_VISUAL.search(title + "\n" + body[:180]) or _COMPARE.search(title))
    target = None
    if blocks and _MASTERY.search(title):
        target = _group_claim(blocks, body)
    if blocks and not target and mode == "concept" and _TABLE.search(body):
        target = _threshold_claim(blocks, title, body)
    if target:
        text, term = target
        accepted.update(evidence_only=True, required_term=term, body=text, claim_hashes=[_claim_hash(text)])
        return accepted, ""
    if visual or _TABLE.search(body):
        prose = explicit_claims(body)
        if not prose and mode == "concept":
            prose = _opening_claim(body)
        claims = [item for item in _prefer_original(prose, blocks)
                  if not re.search(r"记忆法|回忆提示|把前面|同一张图|本讲要点|据图|上一页|内环是", item)]
        indexed = [_INDEXED.sub("", item) for item in claims if _INDEXED.search(item)]
        claims = [item for item in claims if not _INDEXED.search(item)]
        if (len(indexed) >= 2 and not _TABLE.search(body) and not _VISUAL.search(title)
                and _SUBSTANTIVE.search(title)):
            # A prose mechanism list may accompany a figure. It is evidence for a new
            # standalone question, not itself an acceptable sentence to copy.
            accepted.update(body="\n".join(indexed), question_focus="mechanism")
            return accepted, ""
        formula_page = bool(re.search(r"公式|方程|定理|定律", title))
        if (not visual and mode == "concept" and body.count("$$") >= 2
                and (formula_page or not claims and body.count("$$") >= 4)):
            # A worked derivation may end in a reference table. Restore independent,
            # explicitly written equations and their conditions, never the cells.
            prose = "\n".join(_safe_prose(body))
            equations = [line for line in body.splitlines()
                         if line.startswith("$$") and line.endswith("$$") and "=" in line
                         and "|" not in line and not _UNCERTAIN.search(line)]
            if len(equations) >= (1 if formula_page else 2) and len(re.findall(r"[\u3400-\u9fff]", prose)) >= 25:
                accepted.update(body="\n".join([prose, *equations]), question_focus="formula")
                return accepted, ""
        if not claims:
            return None, "visual"
        # Ordinary lecture pages with an illustrative table retain their independent prose.
        # Never pass the table itself, its interpretations or detached cell values to the model.
        if visual:
            if len(claims) == 1 and "因此" in claims[0]:
                cause = re.search(r"(?:不能|无法|不具备)[\u3400-\u9fff]{2,8}(?=而(?:必须|需|只能))", claims[0])
                if cause and claims[0].count(cause[0]) == 1:
                    accepted["required_term"] = cause[0]
            accepted.update(evidence_only=True, body="\n".join(claims),
                            claim_hashes=[_claim_hash(claim) for claim in claims])
        else:
            accepted.update(body="\n".join(claims))
    return accepted, ""


def candidates(course):
    points, ignored = [], Counter()
    pages = _reference_pages(course)
    for point in course["points"].values():
        selected, reason = prepare(point, pages.get(point["point_id"], ()))
        if selected:
            points.append(selected)
        else:
            ignored[reason] += 1
    return points, {"policy": _POLICY, "total": len(course["points"]), "eligible": len(points),
                    "excluded": dict(ignored), "method_count": sum(p["review_mode"] == "method" for p in points)}


def _signals(course):
    try:
        from core.class_signals import scores_for
        raw = scores_for(course)
        return raw if isinstance(raw, dict) else {}
    except Exception as error:
        # Classroom evidence is entirely optional. Do not expose transcripts or filenames.
        logging.debug("课堂证据未接入，沿用精讲与自测记录 (%s)", type(error).__name__)
        return {}


def _weight(row):
    if not isinstance(row, dict):
        return 0.0
    try:
        score = float(row["score"])
        confidence = float(row["confidence"])
        emphasis = float(row.get("emphasis") or 0)
    except (KeyError, TypeError, ValueError, OverflowError):
        return 0.0
    if not (0 < score <= 1 and .6 <= confidence <= 1 and math.isfinite(emphasis)):
        return 0.0
    return score * confidence * (3.5 if emphasis > 0 else 2.5)


def select(course, memory, recent, *, limit=DEFAULT_LIMIT):
    if type(limit) is not int or limit not in LIMITS:
        raise ValueError("请选择 8、12、20 题或全部可考点。")
    points, scope = candidates(course)
    n = min(limit or len(points), len(points))
    signals = _signals(course) if n and n < len(points) else {}
    weakness = {p["point_id"]: p["count"] for p in memory}
    chosen, remaining = [], []
    for i, point in enumerate(points):
        ident = point["point_id"]
        penalty = 0 if ident in weakness else recent.get(ident, 0)
        boost = _weight(signals.get(ident))
        value = (2 * bool(_SUBSTANTIVE.search(point["title"])) + 1.5 * bool(point.get("summary_cited"))
                 + boost - penalty - (2.5 if point["review_mode"] == "method" else
                                      1.5 if point["review_mode"] == "mixed" else 0))
        # Keep broad coverage even when every slide shares the same outline heading.
        band = (i * min(5, n)) // max(1, len(points))
        remaining.append((point, value, band, boost))
    bands, topics = Counter(), Counter()
    if n == len(points):
        chosen = remaining
    else:
        while len(chosen) < n:
            def rank(item):
                pt, value, band, _ = item
                key, topic = pt["point_id"], pt.get("topic")
                weak = weakness.get(key, 0)
                return (value + (5 + weak if weak else 0)
                        - 1.75 * bands[band] - (1.5 * topics[topic] if topic else 0))

            next_point = max(remaining, key=rank)
            chosen.append(next_point)
            remaining.remove(next_point)
            bands[next_point[2]] += 1
            topics[next_point[0].get("topic")] += 1
    scope.update(limit=limit, selected=n, classroom=any(x[3] for x in chosen),
                 method_selected=sum(x[0]["review_mode"] == "method" for x in chosen))
    return [x[0] for x in chosen], scope


def _plain(text):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\\[,;!]", "", text)
    text = re.sub(r"\\(?:mathrm|text|mathbf|textbf|left|right)\b", "", text)
    return re.sub(r"[\s\$\*\x60{}\\]", "", text).casefold()


def _compares_items(prompt, target):
    # A lower/upper bound next to a number is not a comparison of two objects.
    text = _plain(prompt.replace("____", target))
    text = re.sub(r"不(?:得)?(?:高于|低于)(?=[+-]?\d)", "", text)
    return bool(_COMPARE.search(text))


def _check_diagnostic_context(body, prompt, target):
    """Guard explicit scope conditions when asking for numerical diagnostic criteria."""
    statement = _plain(prompt.replace("____", target))
    if not ("诊断" in statement and re.search(r"\d", statement)):
        return
    # Restrict the check to sentences defining a numerical diagnosis. Later sections
    # may discuss a different population or treatment in an unrelated case.
    original = "。".join(_plain(s) for s in re.split(r"[。！？\n]", body) if "诊断" in s and re.search(r"\d", s))
    if not original:
        return
    adult = re.search(r"(?:≥|>=|geq?|年满|满)(\d{1,3})岁(?:成年人|成人)", original)
    if adult and not re.search(r"成年人|成人|(?:≥|>=|geq?|年满|满|不小于)" + adult[1] + r"岁|"
                               + adult[1] + r"岁(?:及)?以上", statement):
        raise ValueError("请保留讲义中诊断阈值适用的年龄或人群限定。")
    if (re.search(r"未(?:经)?(?:使用|服用)[\u3400-\u9fff]{0,6}药物?的?情况", original)
            and not re.search(r"(?:未|无|没有|不曾|未经).{0,10}(?:用药|服药|药物?|治疗)", statement)):
        raise ValueError("请保留诊断阈值对用药状态的限定，可在题干给出或作为这一空的答案。")


# A closed set prevents accidentally publishing a free-form rubric or answer.
# Store separately so original-sentence checks keep operating on the source text.
ANSWER_KINDS = ("总称","大类","亚类","具体名称","药物类别","靶点类型","受体亚型","病理状态","症状","作用部位",
                "生理指标","作用机制","变化方向","适用条件","术语","变量","单位","数值和单位","公式","方法名称")


def display_prompt(item):
    kind = item.get("answer_kind")
    if kind in ANSWER_KINDS:
        return f"【填{kind}】 {item['prompt']}"
    return item["prompt"]


def answer_scope(prompt, answer, supplied):
    """Name the required level on two unambiguous frames, without rewriting source text."""
    if supplied:
        return supplied
    left, _, right = _plain(prompt).partition("____")
    term = _plain(answer).strip("。;,.")
    if (term in {"酶", "离子通道", "转运体", "受体"}
            and left.endswith("作用于")
            and re.match(r"^[,、;。][^,;。]{1,24}作用于(?:酶|离子通道|转运体|受体)(?:$|[。;,])", right)):
        return "靶点类型"
    if (left.endswith(("与", "和", "同")) and right.startswith(("合用", "联合使用", "联用"))
            and term.endswith(("利尿药", "拮抗药", "阻断药", "抑制药", "激动药", "类药物", "类药", "类抗生素"))):
        return "药物类别"
    return ""


def _check_standalone(prompt, answer, answer_kind=""):
    """Avoid unqualified treatment instructions and items that give their own clue."""
    before, _, after = prompt.partition("____")
    left, right = _plain(before), _plain(after)
    # Check only exact duplicated words at the blank. Never rewrite or trim a chemical name.
    for word in ("受体", "通道", "抑制剂", "激动剂", "激动药", "拮抗剂", "阻断药",
                 "阻滞剂", "电流", "电压", "速度", "压强", "浓度", "常数", "方程式", "定律"):
        if ((answer.endswith(word) and right.startswith(word))
                or (left.endswith(word) and answer.startswith(word))):
            raise ValueError("把参考答案填回去后专业词重复了。只遮住原词的完整范围，或只提交空位内缺的部分。")
    if (re.search(r"(?:不宜|不可|不能|无法)(?:仅|只|简单地?|笼统地?|一概|全部|都){0,3}(?:归为|归于|称为|看作|视作|算作|等同于)(?:单一的?|仅仅是)?$", left)
            and not re.search(r"二选一|从.{1,24}(?:中选|中挑)|选项|备选", left + right)):
        raise ValueError("不能只凭“不能归为”反猜一个类别。请改问能确定的正向关系或给出有限选项。")
    if re.search(r"(?:为|是|指)\s*[（(]\s*(?:请)?(?:写出|填入|填写|填出|作答)[^（）()]{0,28}[）)]\s*[。.]?\s*$", after):
        raise ValueError("空位之外还有未填完的问句。请只保留一个完整句子，用 answer_kind 标明答题范围。")
    if (answer in {"上游","下游","前者","后者","这里","此处"}
            and re.search(r"^(?:受体|分子|蛋白|物质|信号|该物质|该反应)(?:位于|在|处于)$", _plain(before))):
        raise ValueError("没有说明相对哪一个环节。请写明比较对象或改问靶点。")
    if answer in {"选择性","直接","间接","主要","显著","明显","大幅","通常","同时","特异性"}:
        raise ValueError("仅填一个修饰词可以有多种正确说法。请给出区别条件、改问决定性的专业对象或靶点。")
    if answer in {"干咳", "干性咳嗽", "咳嗽"} and re.search(
            r"干咳|干性咳嗽|咳嗽", before + after):
        raise ValueError("前后两句出现了答案或其同义表述，请改考原因或作用环节。")
    statement = _plain(before + answer + after)
    if (re.search(r"^(?:青少年|青年|中年|老年|青壮年|年轻|中老年|高龄)(?:人群|患者|人|病人)?$", answer)
            and re.search(r"心输出|心排出|肾素|血糖|血压|心率|生理指标", before + after)
            and not re.search(r"年龄|岁|分组标准", before + after)):
        raise ValueError("生理指标不能唯一确定年龄人群。请给出人群和条件，改问受影响的途径。")
    if answer in {"幅度","强度","程度","大小"} and re.search(
            r"(?:效应|反应|影响|作用)(?:的)?\s*$",before) and re.match(r"\s*(?:相同|相等|一致|一样|不同|有别)",after):
        raise ValueError("反应的大小、方向等都有可能成立，请给出可区分的条件，改问决定反应的因素。")
    if (answer.endswith("激素") and answer_kind not in {"总称","大类"} and re.search(r"分泌(?:的)?变化", after)
            and not re.search(r"上升|下降|增加|降低|减少|增多|总称|类|统称", before+after)):
        raise ValueError("多种成分都可能有变化。请注明要填总称，或给出特定变化方向和来源。")
    if (_CLINICAL_DIRECTIVE.search(statement)
            or re.search(r"(?:被列为|属于).{0,20}禁忌人群|(?:须|必须|应当)(?:同时)?(?:配合|使用|给予).{0,14}(?:注射|药物|治疗|除颤)", statement)
            or re.search(r"患者(?:一律|绝对|必须)?禁用|(?:故|因此|所以|因而)(?:须|必须|应当)同时(?:配合|使用|给予)|"
                  r"(?:故|因此|所以|因而)(?:无停药反跳|不引起.{1,10}(?:。|$))", statement)
            or (re.search(r"药物|患者|给药|治疗|用药|急救|心脏|停药|处方|临床|注射|处置|素(?:时|后|可)|药品", statement)
                and re.search(r"一律|必然不会|绝不(?:会|引起)|必须立即|应立即(?:静脉|注射)|均不得使用|(?:须|必须|应当)(?:同时)?(?:配合|使用|给予)", statement))):
        raise ValueError("这道题把机制或单一资料外推成了绝对临床结论。请改考作用环节或条件，不拟处理方案。")


def question_frame(prompt, answer):
    """Keep a small, attempt-local index. Do not conflate all questions with a shared answer."""
    left, _, right = prompt.partition("____")
    anchors = set(re.findall(r"(?<![a-zA-Z])[A-Z][a-zA-Z]{1,10}(?![a-zA-Z])", left))
    anchors -= {"II", "III", "IV", "VI", "VII", "VIII", "IX", "XI", "XII"}
    operation = re.match(r"降解|排泄|结合|分泌|释放|合成|催化|转化|分解|聚合|电离|吸收|氧化|还原", right.strip())
    def compact(value):
        value = re.sub(r"\\(alpha|beta|gamma|delta)(?![a-zA-Z])",
                       lambda m: dict(alpha="α", beta="β", gamma="γ", delta="δ")[m[1]], value)
        return re.sub(r"[，,。.:：;；、_()（）]", "", _plain(value))
    target = compact(answer)
    left, right = compact(left), compact(right)
    clues = set()
    # Only a verbatim, specific clause reveals the answer. A common term, unit
    # or direction anywhere else in the test is not sufficient.
    if 3 <= len(target) <= 20 and re.search(r"[\u3400-\u9fff]", target) and not _NUMERIC.fullmatch(target):
        for length in (0, 3, 6):
            if len(left) >= length and len(right) >= 6 - length:
                clues.add((left[-length:] if length else "") + target + right[:6-length])
    return (target, operation[0] if operation else "", anchors, clues, left, right)


def check_against_sheet(current, previous):
    target, operation, anchors, clues, left, right = current
    for other, verb, subjects, signals, stem, suffix in previous:
        if (len(target) >= 2 and target == other and operation and operation == verb
                and anchors.intersection(subjects)):
            raise ValueError("另一题已考同一对象和关系，请换考点或改问不同的条件。")
        if (any(s in stem or s in suffix for s in clues) or
                any(s in left or s in right for s in signals)):
            raise ValueError("与另一题的题干拼读就能直接抄出答案，请改问不同的机制或条件。")


def check_item(point, prompt, answer, *, answer_kind=""):
    """Reject high-confidence defects. Clinical cut-offs and identifiers remain valid."""
    mode = point.get("review_mode")
    if not mode:  # Compatibility with attempts created before the focus policy.
        return
    question = prompt.replace("____", "　")
    if len(re.findall(r"[\u3400-\u9fffA-Za-z0-9]", question)) < 4:
        raise ValueError("题干过短，请写明考查对象与条件。")
    target = re.split(r"[；;。\n]|(?:[（(](?:允许|也可|亦可|同义|或|答))", answer, maxsplit=1)[0]
    norm = _plain(re.sub(r"^(?:标准答案|参考答案|答案)\s*[:：]\s*", "", target)).strip("，。,：:、")
    if answer_kind and (answer_kind in norm or norm in answer_kind):
        raise ValueError("答题范围含有答案原词，请删除该提示或改换考查对象。")
    _check_standalone(prompt, norm, answer_kind)
    if not norm or norm in {"略", "不详", "见课件", "见讲义", "无答案", "见图", "无法确定", "待确认"}:
        raise ValueError("需要明确的参考答案。")
    if re.search(r"(?:第\s*)?\d+(?:\s*[-–—~至]\s*\d+)?\s*章|第[一二三四五六七八九十百]+章", question):
        raise ValueError("不要依赖教材章节编号，请直接说明专业概念。")
    if _INDEXED.search(question) or re.search(r"的\s*[：:]\s*[(（]\s*\d+\s*[)）]", question):
        raise ValueError("不要照抄残缺的小标题和编号，请改成有主语、条件与结果的完整题干。")
    if _UNANSWERABLE.search(question):
        raise ValueError("请移除页码或对缺失图表、原题的依赖，把必要条件完整写入题干。")
    focus = point.get("question_focus")
    if focus == "classification" and not point.get("required_term"):
        unnamed = re.search(r"(?:某一?类|某种|有一类|有一种|某个)(?!别)", question)
        asks_class = re.search(r"(?:属于|归入|归为|分为|判为|应为|这类是|该类是|这[一类种]?(?:就)?是)\s*____", prompt)
        if ((unnamed and asks_class) or re.search(
                r"(?:(?:一类|这类|该类|哪类|哪一类)(?:药物?|物质|方法)|类别|哪一种).{0,8}____", prompt)):
            raise ValueError("共同作用可能对应多个类别。请给出具体对象，改考其特异靶点、直接机制或适用条件。")
    # A middle link written "X ↓" in the source must not become a directionless "X".
    # Leave ordinary sequences and questions that supply the direction outside the blank alone.
    if "____" in prompt and point.get("body"):
        def chain(text):
            return _plain(re.sub(r"\\(?:long)?(?:right)?arrow|[-=]+>|[⇒⟶]", "→", text, flags=re.I))
        if "→____→" in chain(prompt):
            source = chain(point["body"])
            if ("→" + norm + "→" not in source and re.search(
                    "→" + re.escape(norm) + r"(?:[↑↓]|上升|下降|增加|减少|升高|降低|增强|减弱)→", source)):
                raise ValueError("原文中的中间环节包含变化方向。请把方向写在空位外，或将变量和变化方向一起作为答案。")
    if focus == "cause" and point.get("cause_term") and not point.get("evidence_only"):
        cause = _plain(point["cause_term"])
        if not (cause in norm or len(norm) >= 3 and norm in cause):
            raise ValueError("该页明确说明了原因，请考诱因本身，不考症状出现的位置、清单顺序或细枝末节。")
    if re.search(r"(?:抗生素|抗菌药|素类).{0,24}对[^，。；]{0,24}菌(?:最为|最|较|高度|不)?敏感", question):
        raise ValueError("请核对作用方向。病原体对药物敏感，药物对病原体有效。")
    if _TRIVIA.search(question):
        raise ValueError("请改考专业概念或规律，跳过出处、背景和案例原值。")
    # A two-character morpheme in a longer term (e.g. 氨基 in 氨基酰) is not
    # necessarily the disclosed answer. Reserve hard rejection for clear cases.
    if len(norm) >= 3 and norm in _plain(question) and not _NUMERIC.fullmatch(norm):
        raise ValueError("题干已出现参考答案，请改写。")
    tail = _plain(prompt.partition("____")[2])
    if (re.search(r"(?:预防|治疗|应对|处理)的(?:关键|重点|核心)|换句话说|也就是|即指|又称|也称", tail)
            and any(norm[i:i+2] in tail for i in range(len(norm) - 1))):
        raise ValueError("空位后的提示复述了参考答案，请改考因果或删去同义提示。")
    if point.get("body"):
        _check_diagnostic_context(point["body"], prompt, target)
    if point.get("evidence_only") or ("body" in point and _compares_items(prompt, target)):
        original = prompt.replace("____", answer if point.get("evidence_only") else target.strip())
        references = point.get("claim_hashes") or [_claim_hash(x) for x in explicit_claims(point.get("body", ""))]
        if _claim_hash(original) not in references:
            raise ValueError("图表或比较题必须取正文明确原句，仅把一个术语替换为 ____，"
                             "答案只填原词。不得读表推断、跨项比较或考单格数据。")
        if point.get("required_term") and norm != _plain(point["required_term"]):
            raise ValueError("这条按课件核实过的分类或阈值，请只遮住 required_term 所示词项。")
        if _NUMERIC.fullmatch(norm.split("(", 1)[0]) and not (_CORE_NUMBER.search(question) or point.get("required_term")):
            raise ValueError("图表页请只考原句中的概念，不要回忆单格数值。")
    if _NUMERIC.fullmatch(norm.split("(", 1)[0]):
        if not _CORE_NUMBER.search(question) and mode in ("method", "mixed"):
            raise ValueError("例题或背景混合页请只考可迁移的解法、机制或判据，不得填原始数值。")
        if (not point.get("required_term") and not _CORE_NUMBER.search(question)
                and re.search(r"\d+(?:\.\d+)?[%％]", _plain(question))
                and re.search(r"上升|下降|升高|降低|各降|各增|变化|减少|增加|降幅|增幅", question)):
            raise ValueError("不复现例题的百分比和计算结果，请改考变量关系、变化方向或适用条件。")
        if _STAT.search(question) or (re.search(r"(?:18|19|20)\d\d年?$", norm) and "年" in question + target):
            raise ValueError("不要考背景统计、上市或获奖年份。")
        if re.search(r"本次|本例|例题|患者.{0,10}(?:服用|给药|年龄)|口服某药|样本量|研究中", question):
            raise ValueError("请考能迁移到其他题的规律，不要回忆案例参数。")
        if re.search(r"\d", norm) and "body" in point:
            source = _plain(point["body"])
            values = set(re.findall(r"\d+(?:\.\d+)?", norm.split("(", 1)[0]))
            if not values <= set(re.findall(r"\d+(?:\.\d+)?", source)):
                raise ValueError("此数值没有讲义依据，请考概念、条件或有明确出处的常量。")
