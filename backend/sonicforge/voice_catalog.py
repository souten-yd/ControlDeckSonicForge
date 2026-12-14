"""日本語のIrodoriキャラクター音声で使う見本の文、感情と乱数の既定値。"""

from __future__ import annotations

# design で identity を確定させるときに読ませる文。**この一本が声そのものになる。**
#
# design は一度しか呼べない（本文が変われば別人になるため）ので、この一本で
# キャラクターの声域を決める。平静・注意・緊迫・安堵を通してあるのは、あとで
# 感情の乗った台詞を複製するときに、複製元が持っていない喋り方を要求しないため
# である。実測で、この形の見本から複製すると感情の乗った台詞でも identity が
# 保った（MFCC 余弦 0.978 〜 0.993）。
#
# 読みの割れる固有名詞と数字を避けてある。ICL では書き起こしと音が一致している
# ことが効くので、読みが揺れる語を入れると条件が崩れる。
#
# 日本語は短く無害な文にした（2026-12-07）。長い見本では、声の複製が見本の文の続きとして
# 台詞を読み、見本の終わり（「…ゆっくり休んでください」）が台詞の頭に混ざった（ChaosHead の
# デモ 37 行中 7 行、SonicForge の測定で 28 行中 4 行。seed を替えて作り直しても消えない）。
# 同じ 28 行で短い見本の声は、混入 0・暴走 0・読みの誤り率 0.051（長い見本 0.084）・1 行
# 26.5 秒（長い見本は作り直しを含めて 137 秒）。同じ声の台詞どうしの MFCC 余弦は 0.936
# （長い見本 0.940）で、声の揃い方は変わらなかった。音の班も「はい。わかりました。」で
# 混入を止めた。前の長い見本で作った声はそのまま使える（見本の文は声ごとに保存してある）。
LONG_ANCHOR_TEXT_JA = (
    "こんにちは。今日はよろしくお願いします。少しお話をさせてください。"
    "ここから先は、足元に気をつけて進んでください。"
    "待って。今、何か聞こえました。息を止めて、そのまま動かないで。"
    "……大丈夫、行ってしまったようです。"
    "よかった、本当によかった。これで先へ進めます。"
    "今日はここまでにしましょう。ゆっくり休んでください。"
)

ANCHOR_TEXT: dict[str, str] = {
    "ja": "はい。わかりました。",
    "en": (
        "Hello there. It is good to meet you. Let me tell you a little about today. "
        "From here on, watch your footing and keep close to the wall. "
        "Wait. I heard something just now. Hold your breath and do not move. "
        "It is all right. Whatever it was, it has gone. "
        "That is a relief, a real relief. We can go on from here. "
        "Let us stop for today. Get some rest, you have earned it."
    ),
    "zh": (
        "你好，很高兴见到你。让我来介绍一下今天的情况。"
        "从这里往前走，注意脚下，靠着墙走。"
        "等一下。我刚才听到了什么。屏住呼吸，别动。"
        "没事了，不管是什么，已经走远了。"
        "太好了，真是太好了。我们可以继续往前走。"
        "今天就到这里吧。好好休息一下。"
    ),
    "ko": (
        "안녕하세요. 만나서 반갑습니다. 오늘 이야기를 조금 해보겠습니다. "
        "여기서부터는 발밑을 조심하면서 벽을 따라 걸어 주세요. "
        "잠깐만요. 방금 무슨 소리가 들렸어요. 숨을 참고, 움직이지 마세요. "
        "괜찮아요. 무엇이었든 이미 지나갔어요. "
        "다행이에요, 정말 다행이에요. 이제 앞으로 나아갈 수 있어요. "
        "오늘은 여기까지 하죠. 푹 쉬세요."
    ),
}
DEFAULT_ANCHOR_LANGUAGE = "en"

# design を呼ぶときの既定の seed。
#
# seed を置けば design はバイト単位で再現する（実測: 同じ注文文・同じ本文・
# seed=777 で 2 回、sha256 一致）。声の定義には必ず seed を残す——見本の音が
# 失われても、注文文と本文と seed があれば同じ声を作り直せる。
DEFAULT_DESIGN_SEED = 777

# seed として受け付ける範囲。torch.manual_seed が受ける範囲に収める。
DESIGN_SEED_MIN = 0
DESIGN_SEED_MAX = 2**31 - 1

# 感情別の見本を作るときに、**複製に読ませる**文。
#
# design を感情ごとに呼ぶことはできない。本文が変われば別人になり、1 回の呼び出しに
# batch でまとめても変わらない（実測: 平静/喜/怒/哀を 1 回でまとめて作り、MFCC 余弦は
# 最小 0.703。別々に呼んだとき 0.695 と同じ水準）。
#
# そこで identity を決める見本を design で一本だけ作り、感情別の見本は **その見本から
# clone で** 作る。複製は喋り方も写すので、感情の乗った文を複製の本文に渡せば、その
# 口調の見本が手に入る。identity は複製経路が保つ（実測: 余弦 0.978 〜 0.993）。
#
# neutral は identity の見本そのものを使う。切り分けではなく、複製もしない。
#
# 読みの割れる固有名詞や数字を避けてある。ICL は書き起こしと音の一致で効くため。
EMOTIONS: tuple[str, ...] = ("neutral", "joy", "anger", "sorrow")

EMOTION_ANCHOR_TEXT: dict[str, dict[str, str]] = {
    "ja": {
        "neutral": ANCHOR_TEXT["ja"],
        "joy": "やった、ついにできた。本当に嬉しいよ、ずっと待っていたんだ。",
        "anger": "ふざけるな。何度言えば分かるんだ、いい加減にしてくれ。",
        "sorrow": "もう、どうしようもないんだ。全部、僕のせいだったんだよ。",
    },
    "en": {
        "neutral": ANCHOR_TEXT["en"],
        "joy": "We did it, we finally did it. I am so happy, I have waited so long for this.",
        "anger": "That is enough. How many times do I have to say it before you listen to me?",
        "sorrow": "There is nothing left to do. All of it was my fault, and I knew it.",
    },
    "zh": {
        "neutral": ANCHOR_TEXT["zh"],
        "joy": "太好了，终于成功了。我真的很开心，等了这么久。",
        "anger": "别开玩笑了。我说了多少遍你才明白，够了。",
        "sorrow": "已经没有办法了。全都是我的错，我一直都知道。",
    },
    "ko": {
        "neutral": ANCHOR_TEXT["ko"],
        "joy": "해냈어요, 드디어 해냈어요. 정말 기뻐요, 오래 기다렸거든요.",
        "anger": "장난치지 마세요. 몇 번을 말해야 알아듣나요, 이제 그만하세요.",
        "sorrow": "이제 어쩔 수가 없어요. 전부 제 잘못이었어요.",
    },
}

# 使う側が書いてくる言い方を、持っている見本に寄せる。preset は instruct に何でも
# 書けるが、design と clone は「持っている見本の分だけ」しか出せない。当たらな
# かったものは neutral に落とす——黙って別の感情を出すより、平静に読むほうがよい。
_EMOTION_SYNONYMS: dict[str, str] = {
    "neutral": "neutral", "平静": "neutral", "普通": "neutral", "calm": "neutral",
    "落ち着": "neutral", "淡々": "neutral", "flat": "neutral", "normal": "neutral",
    "joy": "joy", "happy": "joy", "喜": "joy", "嬉": "joy", "楽し": "joy",
    "明る": "joy", "excited": "joy", "cheerful": "joy",
    "anger": "anger", "angry": "anger", "怒": "anger", "激": "anger",
    "furious": "anger", "mad": "anger",
    "sorrow": "sorrow", "sad": "sorrow", "哀": "sorrow", "悲": "sorrow",
    "沈ん": "sorrow", "寂し": "sorrow", "depressed": "sorrow",
}


def emotion_anchor_text(language: str | None, emotion: str) -> str:
    table = EMOTION_ANCHOR_TEXT.get(str(language or ""), EMOTION_ANCHOR_TEXT[DEFAULT_ANCHOR_LANGUAGE])
    return table.get(emotion, table["neutral"])


def normalize_emotion(value: str | None, available: list[str] | tuple[str, ...]) -> str:
    """書かれた言い方を、その声が持っている見本の名前に寄せる。

    当たらなければ neutral。available に neutral すら無ければ最初の一つ。
    """
    text = str(value or "").strip().lower()
    matched = ""
    if text:
        for needle, label in _EMOTION_SYNONYMS.items():
            if needle in text:
                matched = label
                break
    if matched and matched in available:
        return matched
    if "neutral" in available:
        return "neutral"
    return available[0] if available else "neutral"


def anchor_text(language: str | None) -> str:
    return ANCHOR_TEXT.get(str(language or ""), ANCHOR_TEXT[DEFAULT_ANCHOR_LANGUAGE])
