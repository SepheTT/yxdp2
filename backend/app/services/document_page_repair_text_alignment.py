"""Text alignment shared by the checked-page draft and its sealed proof.

Normalization, reader units, and OCR occurrence lookup come from the
2026-12-16 label census (labelscan/lib/fast_compare.py).
"""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
import ctypes
from ctypes.util import find_library
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
import html
from html.parser import HTMLParser
import re
import sys
from threading import Lock
import unicodedata

from app.services.document_page_repair_review import ReviewError

_icu_lock = Lock()


@lru_cache(maxsize=1)
def _icu_transliterator():
    library = "/usr/lib/libicucore.A.dylib" if sys.platform == "darwin" else find_library("icui18n")
    if not library:
        raise ReviewError("page_repair_checked_text_icu_unavailable")
    try:
        icu = ctypes.CDLL(library)
        version = re.search(r"\.so\.(\d+)", library)
        suffix = "_" + version[1] if version else ""
        open_trans = getattr(icu, "utrans_openU" + suffix)
        open_trans.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_int, ctypes.c_void_p,
                               ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int32)]
        open_trans.restype = ctypes.c_void_p
        transliterate = getattr(icu, "utrans_transUChars" + suffix)
        transliterate.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int32),
                                  ctypes.c_int32, ctypes.c_int32, ctypes.POINTER(ctypes.c_int32),
                                  ctypes.POINTER(ctypes.c_int32)]
        transliterate.restype = None
        name = "Traditional-Simplified"
        status = ctypes.c_int32()
        handle = open_trans(name.encode("utf-16-le"), len(name), 0, None, 0, None, ctypes.byref(status))
        if not handle or status.value > 0:
            raise ValueError
    except (AttributeError, OSError, ValueError) as exc:
        raise ReviewError("page_repair_checked_text_icu_unavailable") from exc
    return handle, transliterate


@lru_cache(maxsize=10000)
def simplified(char):
    if not "\u3400" <= char <= "\u9fff":
        return char
    with _icu_lock:
        handle, transliterate = _icu_transliterator()
        buffer = (ctypes.c_uint16 * 12)(ord(char))
        length, end, status = ctypes.c_int32(1), ctypes.c_int32(1), ctypes.c_int32()
        transliterate(handle, buffer, ctypes.byref(length), 12, 0, ctypes.byref(end), ctypes.byref(status))
    return "".join(chr(buffer[i]) for i in range(length.value)) if status.value <= 0 else char


TRANSFORM = re.compile(
    r"【\s*[?？]\s*】|&(?:#(?:x[0-9a-f]+|\d+)|[a-z]+);|</?(?:sup|sub)>"
    r"|</?(?:br|i|b|strong|em|span)(?:\s+[^<>]*?)?\s*/?>"
    r"|\\(?:mathrm|mathbf|mathit|operatorname|textbf|text)\s*\{"
    r"|\^\s*\{\s*\\(?:circ|degree)\s*\}|\\(?:circ|degree|mug|mum|mul|geqslant|leqslant|geq|leq|ge|le|ne|neq|times|cdot|pm|mu|sim|textmu)(?![A-Za-z])"
    r"|\\[%~]|[<>=]\s*=|\^\{[^{}]+\}|_\{[^{}]+\}|\^(?=[+-]?[0-9A-Za-z])|(?<=[0-9A-Za-z}])_(?=[+-]?(?:\d|[A-Za-z]{1,7}(?![A-Za-z])))|[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ]+|[₀₁₂₃₄₅₆₇₈₉₊₋ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ]+",
    re.I)
LATEX = {**dict.fromkeys(('geqslant','geq','ge'),'≥'), **dict.fromkeys(('leqslant','leq','le'),'≤'),
         'ne':'≠','neq':'≠','times':'×','cdot':'·','pm':'±','mu':'μ','textmu':'μ','mug':'μg','mum':'μm','mul':'μl','circ':'°','degree':'°','sim':'~','~':'~','%':'%'}
SUP = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ", "0123456789+-abcdefghijklmnoprstuvwxyz")
SUB = str.maketrans("₀₁₂₃₄₅₆₇₈₉₊₋ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ", "0123456789+-aehijklmnoprstuvx")
SENTENCE_STOP = re.compile(
    r"[。！？]+|[!?]+|(?<!\b[A-Z])(?<!\bvs)(?<!\bNo)(?<!\bDr)\.(?=\s+[A-Z]|\s*$)"
    r"|\.(?=\s*[\u3400-\u9fff])(?!\d)"
)
CRITICAL = re.compile(
    r"(?:[+-]?\d+(?:\.\d+)*(?:[/~:–-]\d+(?:\.\d+)*)*)"
    r"|[\^_](?:[+\-]?\d+|[A-Za-z]+)|[±≤≥<>≠=%‰×÷]"
    r"|(?<![A-Za-z])(?:mmHg|kPa|mmol|μmol|mol|internationalunits?|mcg|μm|nm|μs|min|[μu]g|ng|mg|kg|μ[Ll]|m[Ll]|[dDcC][Ll]"
    r"|cm|mm|IU|U|g|L|h|d|s|°C|°F)(?![A-Za-z])"
    r"|毫摩尔|微摩尔|千克|毫克|微克|纳克|毫升|微升|国际单位|摄氏度|(?<=[0-9一二三四五六七八九十百半两每])(?:克|升|秒|分钟|小时|毫秒|天|日|周|月|岁|次|片|粒|袋|滴|支)"
    r"|不应|不宜|不可|不得|不能|不必|不建议|不推荐|禁止|禁用|慎用|无需|无须|没有|尚未|避免|除非|勿|否|未|不|无|禁|慎|非"
    r"|每天|每日|每周|每月|每年|每晚|每晨|每隔|隔日|单次|分次|按需|顿服|餐前|饭前|餐中|餐后|饭后|早晚|空腹|睡前"
    r"|[零〇一二三四五六七八九十百单双半两]+(?=[次天日周月岁时片粒滴支])"
    r"|(?i:(?<![A-Za-z])(?:bid|tid|qid|qod|qd|qhs|prn|no|not|never|without)(?![A-Za-z]))"
)
MEASURE_NUMBER=re.compile(
    r"[零〇一二三四五六七八九十百两]{1,4}(?=个?(?:次|克|千克|毫克|微克|毫升|天|日|周|月|岁|年|小时|分钟|秒|片|粒|袋|滴|支))"
)
HAN_DIGITS=dict(zip("零〇一二三四五六七八九两",(0,0,1,2,3,4,5,6,7,8,9,2)))
HAN_POSITION={"十":10,"百":100}

def measure_digits(text):
    if len(text)==1 and text in HAN_POSITION:
        return str(HAN_POSITION[text])
    if not any(x in HAN_POSITION for x in text):
        return "".join(str(HAN_DIGITS[x]) for x in text)
    total, digit=0,None
    for c in text:
        if c in HAN_POSITION:
            total+=(1 if digit is None else digit)*HAN_POSITION[c]
            digit=None
        else:
            digit=HAN_DIGITS[c]
    return str(total+(digit or 0))

@lru_cache(maxsize=4096)
def normalize(raw):
    out, offsets = [], []
    pos, matches = 0, iter(TRANSFORM.finditer(raw))
    token = next(matches,None)
    flat = []
    while pos < len(raw):
        if token and token.start() == pos:
            value = token.group()
            if value.startswith("【"):
                value = "�"
            elif value.startswith("&"):
                value = html.unescape(value)
            elif value in ("<sup>","<sub>","</sup>","</sub>"):
                value = {"<sup>":"⁁","<sub>":"‸"}.get(value,"")
            elif value.startswith("<") and re.match(r"</?(?:br|i|b|strong|em|span)\b",value,re.I):
                value = "\n" if re.match(r"<br\b",value,re.I) else ""
            elif value.startswith("\\"):
                value = "" if value.endswith("{") else LATEX[value[1:].lower()]
            elif re.match(r"\^\s*\{\s*\\(?:circ|degree)",value,re.I):
                value = "°"
            elif value.startswith(("^{","_{")):
                digits=value[2:-1].strip()
                value = (digits if re.fullmatch(r"\[\s*\d[\d ,，\-]*\s*\]",digits)
                         else "" if value.startswith("^") and digits in ("*","®","™","†","‡")
                         else {"^":"⁁","_":"‸"}[value[0]]+digits)
            elif value in ("^","_"):
                value = {"^":"⁁","_":"‸"}[value]
            elif value[0] in "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ":
                value = "⁁"+value.translate(SUP)
            elif value[0] in "₀₁₂₃₄₅₆₇₈₉₊₋ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ":
                value = "‸"+value.translate(SUB)
            else:
                value = {"<":"≤",">":"≥","=":"="}[value[0]]
            flat.extend((char,pos,token.end()) for char in value)
            pos = token.end()
            token = next(matches,None)
            continue
        char = raw[pos]
        if 0xff01 <= ord(char) <= 0xff5e:
            char = chr(ord(char)-0xfee0)
        char = {"℃":"°C","℉":"°F","µ":"μ","−":"-","－":"-","﹣":"-",
                "﹤":"<","﹥":">","≦":"≤","≧":"≥","〜":"~","～":"~","∼":"~"}.get(char,char)
        flat.extend((c,pos,pos+1) for c in simplified(char))
        pos += 1
    compact=[]
    for j,entry in enumerate(flat):
        c,a,b=entry
        if c in "()\n" and j and j+1<len(flat):
            before=next((x[0] for x in reversed(flat[max(0,j-12):j]) if not x[0].isspace()),"")
            after=next((x[0] for x in flat[j+1:j+13] if not x[0].isspace()),"")
            if before.isdigit() and (after.isdigit() or c==")" and after=="("):
                compact.append(("¦",a,b))
                continue
        if not c.isspace():
            compact.append(entry)
    flat=compact
    for match in reversed(list(MEASURE_NUMBER.finditer("".join(c for c,_,_ in flat)))):
        start,end=match.span()
        if start and flat[start-1][0] in ("第","表","图"):
            continue
        a,b=flat[start][1],flat[end-1][2]
        flat[start:end]=[(c,a,b) for c in measure_digits(match[0])]
    for i,(c,a,b) in enumerate(flat):
        before = flat[i-1][0] if i else ""
        after = flat[i+1][0] if i+1<len(flat) else ""
        if c in ("x","X","*") and before.isdecimal() and after.isdecimal():
            c = "×"
        if c in ("–","—","~") and before.isdecimal() and after.isdecimal():
            c = "-"
        if c in ",、;|" and before.isdigit() and after.isdigit():
            following="".join(x[0] for x in flat[i+1:i+5])
            if c=="," and re.match(r"^\d{3}(?!\d)",following):
                continue
            c="¦"
        if c in ".:/~-" and (before.isdigit() and after.isdigit() or c=="." and after.isdigit()):
            pass
        elif c in "+-" and after.isdigit() and not (before and before.isascii() and before.isalnum()):
            pass
        elif c=="·" and before.isascii() and before.isalpha() and after.isascii() and after.isalpha():
            pass
        elif c=="¦":
            pass
        elif c in "⁁‸":
            c={"⁁":"^","‸":"_"}[c]
        elif c in "±≤≥<>≠=%‰×÷�°":
            pass
        elif c == "/" and before.isascii() and before.isalpha() and after.isascii() and after.isalpha():
            pass
        elif unicodedata.category(c)[0] in ("P","S","C") or c=="~":
            continue
        out.append(c)
        offsets.append((a,b))
    return "".join(out), offsets

@dataclass
class Part:
    text: str
    identity: str | None = None

@dataclass
class Hit:
    score: float
    start: int
    end: int

class Corpus:
    def __init__(self, parts):
        self.parts = parts
        normalized = [normalize(p.text.replace("\n", " ").replace("\r", " ")) for p in parts]
        self.offsets = [offsets for _, offsets in normalized]
        self.spans = []
        strings = []
        self.bounds = []
        position = 0
        for key, _ in normalized:
            start = position
            strings.append(key)
            position += len(key)
            self.spans.append((start,position))
            self.bounds.append(start)
        self.key = "".join(strings)
        self.grams = {}

    def part_range(self, start,end):
        if start>=end or not self.parts:
            return []
        lo=max(0,bisect_left(self.bounds,start)-1)
        hi=bisect_left(self.bounds,end)
        return [(i,a,b) for i in range(lo,hi) for low,high in [self.spans[i]]
                if (a:=max(low,start)) < (b:=min(high,end))]

    def excerpt(self, start,end):
        fragments=[]
        for i,a,b in self.part_range(start,end):
            offset = self.spans[i][0]
            raw = self.parts[i].text
            m = self.offsets[i]
            if a-offset==0 and b-offset==len(m):
                fragments.append(raw)
                continue
            low,high=m[a-offset][0],m[b-offset-1][1]
            fragments.append(raw[low:high])
        return "\n".join(fragments)

    def details_by_span(self, start, end):
        return [self.parts[i] for i, _, _ in self.part_range(start, end)]

    def raw_and_offsets(self):
        position = 0
        offsets = []
        for part, ranges in zip(self.parts, self.offsets, strict=True):
            offsets.extend((position + start, position + end) for start, end in ranges)
            position += len(part.text) + 1
        return "\n".join(part.text for part in self.parts), offsets

    def hits(self, query, min_score=.76, wide=False):
        if not query or not self.key:
            return []
        width=len(query)
        exact=[Hit(1,p.start(),p.start()+width) for p in re.finditer(f"(?={re.escape(query)})", self.key)]
        if exact or width<5 or min_score>=1:
            return exact[:48]
        n=3 if width>=9 else 2
        if n not in self.grams:
            index=defaultdict(list)
            for i in range(len(self.key)-n+1):
                index[self.key[i:i+n]].append(i)
            self.grams[n]=index
        index=self.grams[n]
        stripe=range(width-n+1)
        grams=sorted(((len(index.get(query[i:i+n], ())),i) for i in stripe if query[i:i+n] in index))
        if not grams and n==3:
            # A very short negation or numeric change can break every trigram.
            if 2 not in self.grams:
                index=defaultdict(list)
                for i in range(len(self.key)-1):
                    index[self.key[i:i+2]].append(i)
                self.grams[2]=index
            n=2
            index=self.grams[n]
            grams=sorted(((len(index.get(query[i:i+n],())),i) for i in range(width-1) if query[i:i+n] in index))
        if not grams:
            return []
        votes=Counter()
        for count,i in grams[:65]:
            if count>230:
                continue
            for p in index[query[i:i+n]]:
                votes[p-i]+=1+1/count
        candidates=[]
        margin=max(3,min(21,round(width*.15)))
        for predicted,_ in votes.most_common(10 if wide else 6):
            low=max(0,predicted-margin)
            high=min(len(self.key),predicted+width+margin)
            if low>=high:
                continue
            window=self.key[low:high]
            matcher=SequenceMatcher(None,query,window,autojunk=False)
            blocks=[b for b in matcher.get_matching_blocks() if b.size]
            if sum(b.size for b in blocks)<width*min_score*.86:
                continue
            right_cut=max(1,min(8,int(width*.10)))
            first=next((b for b in blocks if b.size>=2),blocks[0])
            last=next((b for b in reversed(blocks) if b.size>=2),blocks[-1])
            for start in {max(0,min(high-1,predicted)), low+first.b, max(low,low+first.b-min(first.a,right_cut))}:
                for end in {min(high,start+width), low+last.b+last.size, min(high,low+last.b+last.size+min(width-last.a-last.size,right_cut))}:
                    if end<=start or end-start<width*.69:
                        continue
                    pair=SequenceMatcher(None,query,self.key[start:end],autojunk=False)
                    if pair.quick_ratio()<min_score:
                        continue
                    score=pair.ratio()
                    if score>=min_score:
                        candidates.append(Hit(score,start,end))
        out=[]
        for h in sorted(candidates,key=lambda h:(-h.score,abs(width-(h.end-h.start)),h.start)):
            if any(overlap_span((h.start,h.end),(x.start,x.end))>.65 for x in out):
                continue
            out.append(h)
        return out[:12]

def overlap_span(a,b):
    return max(0,min(a[1],b[1])-max(a[0],b[0]))/max(1,min(a[1]-a[0],b[1]-b[0]))

def criticals(key):
    return tuple(m[0] for m in CRITICAL.finditer(key))

class VisibleHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.chunks=[]
        self.in_cells=0
    def handle_starttag(self,tag,attrs):
        if tag in {"br","p","div","h1","h2","h3","h4","li","tr","table"}:
            self.chunks.append("\n")
        if tag in {"td","th"}:
            self.in_cells+=1
            self.chunks.append("|")
        if tag in {"sup","sub"}:
            self.chunks.append("<"+tag+">")
    def handle_endtag(self,tag):
        if tag in {"td","th"}:
            self.in_cells=max(0,self.in_cells-1)
        if tag=="tr":
            self.chunks.append("|\n")
        elif tag in {"p","div","h1","h2","h3","h4","li","table"}:
            self.chunks.append("\n")
        if tag in {"sup","sub"}:
            self.chunks.append("</"+tag+">")
    def handle_data(self,data):
        self.chunks.append(data.replace("\n"," ") if self.in_cells else data)

def units(raw):
    if re.search(r"<(?:html|body|table|p|tr|h[1-6])(?:\s|>)",raw,re.I):
        parser=VisibleHTML()
        parser.feed(re.sub(r"^```(?:html)?[ \t]*$","",raw,flags=re.M|re.I))
        raw="".join(parser.chunks)
    raw=re.sub(r"(?:【[?？]】[ \t]*\n){3,}(?:【[?？]】)?","【?】\n",raw)
    from app.services.document_page_repair_whole_page import _reader_lines

    out, prose = [], []

    def emit(text):
        text = text.strip()
        if text:
            out.append(Part(text))

    def flush():
        if not prose:
            return
        text="\n".join(prose)
        start=0
        for hit in SENTENCE_STOP.finditer(text):
            end=hit.end()
            while end<len(text) and text[end] in "）)]”’」』":
                end+=1
            emit(text[start:end])
            start=end
        emit(text[start:])
        prose.clear()

    for line, cells in _reader_lines(raw):
        line=line.strip()
        if cells is not None:
            flush()
            for cell in cells:
                emit(cell)
        elif not line:
            flush()
        elif (line.startswith("#") or re.fullmatch(r"【[^】]{2,24}】|[\d·•— -]{1,9}",line)
              or re.fullmatch(r"(?:\*\*)?\d+(?:\.\d+){1,3}[.．、 ]*[\u3400-\u9fff]{2,15}(?:\*\*)?",line)):
            flush()
            emit(line)
        elif re.match(r"^(?:[-*•]\s+|[（(]\d+[)）]|\d+[、.．]\s*|【[^】]{2,28}】)",line) and not re.match(r"^\d+[.．]\d",line):
            flush()
            prose.append(line)
        else:
            prose.append(line)
    flush()
    return Corpus(out)

def alignment_tokens(key):
    """Keep numbers and other critical tokens whole in the character diff."""
    tokens, spans = [], []
    position = 0
    for token in CRITICAL.finditer(key):
        tokens.extend(key[position:token.start()])
        spans.extend((i, i + 1) for i in range(position, token.start()))
        tokens.append(token[0])
        spans.append(token.span())
        position = token.end()
    tokens.extend(key[position:])
    spans.extend((i, i + 1) for i in range(position, len(key)))
    return tokens, spans
