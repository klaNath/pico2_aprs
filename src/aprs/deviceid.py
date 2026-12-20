"""Mic-E の機種判別(コメントの先頭と末尾に付く機種コード -> 機種名)。

出典: aprs-deviceid(https://github.com/aprsorg/aprs-deviceid)の tocalls.yaml、
commit 57c2a0b3859a4988ba9a127e76d1be89434f31f4 の mice / micelegacy 節。
Hessu, OH7LZB が aprs.fi のために保守。CC BY-SA 2.0
(http://creativecommons.org/licenses/by-sa/2.0/)。
変更点: 機種名(model)だけを残し、メーカー・分類・連絡先などは省いた。

形式(同 README):
- 新形式: コメントの先頭が '`'(メッセージ対応)か "'"(トラッカー)で、末尾に 2 文字の機種コード
- 旧形式(Kenwood): 先頭 1 文字('>' / ']')と、あれば末尾 1 文字
"""

# 新形式の末尾 2 文字 -> 機種名
MICE = {
    b"_ ": "VX-8",
    b'_"': "FTM-350",
    b"_#": "VX-8G",
    b"_$": "FT1D",
    b"_(": "FT2D",
    b"_0": "FT3D",
    b"_3": "FT5D",
    b"_1": "FTM-300D",
    b"_2": "FTM-200D",
    b"_4": "FTM-500D",
    b"_5": "FTM-510D",
    b"_6": "FTX-1",
    b"_7": "FTM-310D",
    b"_)": "FTM-100D",
    b"_%": "FTM-400DR",
    b"(5": "D578UV",
    b"(8": "D878UV",
    b"|3": "TinyTrak3",
    b"|4": "TinyTrak4",
    b"^A": "APRS Connect",
    b"^L": "ESP32 LoRa Tracker LVGL-UI",
    b"^v": "anyfrog",
    b"*v": "KissOZ Tracker",
    b"*9": "AVRT9",
    b":2": "VP-Tracker",
    b" X": "AP510",
    b"[1": "APRSdroid",
}

# 旧形式: 先頭 1 文字 -> (末尾の文字がないときの機種名, {末尾 1 文字: 機種名})
MICE_LEGACY = {
    0x3E: ("TH-D7", {0x3D: "TH-D72", 0x5E: "TH-D74", 0x26: "TH-D75"}),  # '>' / '=' '^' '&'
    0x5D: ("TM-D700", {0x3D: "TM-D710", 0x26: "TM-D750"}),  # ']' / '=' '&'
}

_NEW_PREFIX = (0x60, 0x27)  # '`' "'"


def mice(prefix, comment):
    """prefix: コメント先頭の機種文字(int、なければ None)、comment: その後ろ(高度を除いた bytes)。
    -> (機種名 / None, 機種コードを除いたコメント bytes)。
    末尾の改行の手前にある機種コードも見る(そのときは改行ごと除く)。
    空白は削らない(VX-8 のコード "_ " は空白で終わる)"""
    body = comment.rstrip(b"\r\n")
    if prefix in _NEW_PREFIX:
        if len(body) >= 2:
            name = MICE.get(body[-2:])
            if name is not None:
                return name, body[:-2]
        return None, comment
    ent = MICE_LEGACY.get(prefix)
    if ent is None:
        return None, comment
    if body:
        name = ent[1].get(body[-1])
        if name is not None:
            return name, body[:-1]
    return ent[0], comment
