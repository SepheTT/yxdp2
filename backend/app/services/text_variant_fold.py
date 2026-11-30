"""Fold traditional and variant Chinese characters to their common simplified form.

Name matching only: every entry maps one character to one character, so the
folded text keeps the original length and offsets. Text shown to readers and
source quotes are never folded.
"""
import unicodedata

_PAIRS = (
    '奧奥 註注 膠胶 錠锭 顆颗 劑剂 鈉钠 鉀钾 鈣钙 鎂镁 鐵铁 鋅锌 氫氢 鹽盐 黴霉 環环 頭头 嗎吗 腎肾 醫医'
    ' 藥药 緩缓 釋释 腸肠 衝冲 復复 滅灭 維维 為为 異异 鹼碱 銀银 銅铜 鋁铝 錳锰 鈷钴 價价 諾诺 頸颈'
    ' 羅罗 紅红 綠绿 黃黄 蘇苏 達达 爾尔 寧宁 樂乐 華华 倫伦 蘭兰 麥麦 歐欧 亞亚 東东 貝贝 賽赛 濟济'
    ' 號号 層层 傷伤 療疗 癒愈 瘡疮 癢痒 塗涂 噴喷 霧雾 貼贴 軟软 懸悬 濁浊 漿浆 單单 雙双 參参 蔘参'
    ' 葉叶 莖茎 實实 種种 殼壳 歸归 當当 術术 黨党 澤泽 瀉泻 蓮莲 薑姜 棗枣 蘆芦 薈荟 龍龙 鳳凤 龜龟'
    ' 鱉鳖 驢驴 蠍蝎 蟲虫 蟬蝉 濕湿 熱热 風风 氣气 補补 陰阴 陽阳 腦脑 脈脉 絡络 靈灵 寶宝 鎮镇 靜静'
    ' 潤润 開开 關关 節节 線线 綫线 鏈链 塩盐 糖糖 層层 臟脏 臓脏 腫肿 癥症 瘺瘘 膽胆 臍脐 隻只 條条'
    ' 劑剂 舊旧 新新 濃浓 縮缩 純纯 淨净 潔洁 劃划 計计 錶表 鐘钟 規规 格格 裝装 盒盒 瓶瓶 袋袋'
    ' 廠厂 製制 藥药 業业 團团 責责 產产 廣广 億亿 寧宁 鄭郑 滬沪 遼辽 陝陕 贛赣 閩闽 粵粤 湯汤 飲饮'
    ' 塊块 錢钱 兩两 斤斤 嚴严 證证 準准 診诊 斷断 檢检 驗验 試试 測测 鑒鉴 選选 擇择 適适 應应 對对'
    ' 於于 與与 從从 後后 裏里 裡里 麵面 髮发 鬆松 檯台 臺台 颱台 剋克 鍾钟 藴蕴 蘊蕴 嘔呕 噁恶 惡恶'
    ' 瘧疟 癇痫 癲癫 癱瘫 瘍疡 潰溃 膿脓 濾滤 滲渗 灑洒 燒烧 癆痨 皰疱 癤疖 鬱郁 懼惧 糾纠 紊紊 亂乱'
)
_MAP = {}
for _pair in _PAIRS.split():
    _source, _target = _pair
    if _source != _target:
        _MAP[ord(_source)] = _target


def fold_variants(text):
    """Return ``text`` with one-to-one character folds; length is unchanged."""
    if not text:
        return text
    chars = []
    for char in str(text).translate(_MAP):
        # CJK compatibility ideographs fold to their unified form, one to one.
        if '豈' <= char <= '﫿':
            folded = unicodedata.normalize('NFKC', char)
            char = folded if len(folded) == 1 else char
        chars.append(char)
    return ''.join(chars)
