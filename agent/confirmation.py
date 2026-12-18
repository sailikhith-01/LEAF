"""Turn noisy speech-recognition output into a clear yes / no / send / call decision.

Understands English plus Hindi, Telugu and Japanese answers (native script and romanized).

Why this exists: speech engines are bad at one-word answers. "no" comes back as "know" or "now",
"yes" as "yeah" or "yess", "cancel" as "cancer", and alternatives arrive as a ranked list. This module
looks at ALL alternatives, fixes common mis-hearings, and leans towards "no" whenever it is unsure,
so a mis-heard answer can never run a risky action.
"""
import difflib
import re
from collections.abc import Iterable

YES = "yes"
NO = "no"

KIND_ACTION = "action"   # ordinary "should I do X?" questions
KIND_SEND = "send"       # staged WhatsApp message: "say send or cancel"
KIND_CALL = "call"       # staged WhatsApp call: "say call or cancel"

MAX_ANSWER_TOKENS = 8    # longer than this is chatter or TV in the background, not an answer

_FILLERS = {"uh", "uhh", "um", "umm", "erm", "er", "ah", "oh", "hmm", "hm", "well"}
_ARTICLES = {"a", "an", "the"}
_CONTRACTIONS = {
    "can't": ("can", "not"), "cannot": ("can", "not"), "don't": ("do", "not"), "doesn't": ("does", "not"),
    "didn't": ("did", "not"), "isn't": ("is", "not"), "aren't": ("are", "not"), "wasn't": ("was", "not"),
    "weren't": ("were", "not"), "won't": ("will", "not"), "wouldn't": ("would", "not"),
    "shouldn't": ("should", "not"), "couldn't": ("could", "not"),
}

YES_PHRASES = {
    "yes", "y", "yeah", "yea", "yeh", "yah", "ya", "yep", "yup", "yes please", "yeah sure", "sure", "ok",
    "okay", "okey", "o k", "k", "alright", "all right", "confirm", "confirmed", "proceed", "do it", "go ahead",
    "please do", "absolutely", "definitely", "affirmative", "correct",
    # Hindi
    "haan", "han", "haa", "ha", "ji", "ji haan", "theek hai", "thik hai", "sahi hai", "हाँ", "हां", "हा", "जी", "जी हाँ",
    "जी हां", "ठीक है", "ठीक",
    # Telugu
    "avunu", "sare", "అవును", "సరే",
    # Japanese
    "hai", "はい", "ええ", "うん", "いいよ", "お願いします", "オーケー", "オッケー",
}
NO_PHRASES = {
    "no", "n", "nope", "nah", "nay", "cancel", "stop", "abort", "negative", "never mind", "nevermind",
    "not really", "not now", "no thanks", "no thank you", "do not", "do not do it", "never", "skip it",
    "leave it", "forget it", "do not send", "do not call", "do not proceed", "do not go ahead",
    # Hindi
    "nahi", "nahin", "nai", "nahee", "mat karo", "ruko", "नहीं", "नही", "ना", "मत करो", "रुको", "रद्द", "रद्द करो",
    # Telugu
    "kaadu", "vaddu", "ledu", "కాదు", "వద్దు", "లేదు",
    # Japanese
    "iie", "いいえ", "いや", "やめて", "やめる", "やめてください", "キャンセル", "ストップ",
}
SEND_EXTRA = {
    "send", "send it", "send now", "yes send", "yes send it", "please send", "sent", "sand", "sending",
    "send message", "send the message", "bhejo", "bhej do", "भेजो", "भेज दो", "pampu", "పంపు", "送って", "送信",
    "送信して",
}
CALL_EXTRA = {
    "call", "call now", "start call", "start the call", "place the call", "calling", "yes call",
    "start calling", "make the call", "call karo", "कॉल करो", "फोन करो", "phone karo", "కాల్ చేయి", "電話して",
}

# A lone mis-heard word. Every mapping here leans towards NO or is a spelling variant of YES.
_SINGLE_WORD_FIXES = {
    "know": "no", "now": "no", "noh": "no", "noo": "no", "nooo": "no", "kno": "no", "nor": "no",
    "yas": "yes", "yess": "yes", "yez": "yes", "yis": "yes", "ye": "yes",
    "cancer": "cancel", "cancell": "cancel", "can sell": "cancel",
}
_FUZZY_CUTOFF = 0.8


_SPLIT_RE = re.compile(r"[\s.,;:!?\"\u201c\u201d()\[\]{}\-\u0964\u3002\u3001\uff01\uff1f\u2026]+")


def tokenize(text: str) -> tuple[str, ...]:
    """Split into words without breaking scripts that use combining marks (Hindi, Telugu) or no spaces (Japanese)."""
    cleaned = (text or "").casefold().replace("\u2019", "'")
    words = [w.strip("'") for w in _SPLIT_RE.split(cleaned)]
    tokens: list[str] = []
    for word in words:
        if not word:
            continue
        if word in _CONTRACTIONS:
            tokens.extend(_CONTRACTIONS[word])
        elif word not in _FILLERS and word not in _ARTICLES:
            tokens.append(word)
    return tuple(tokens)


def _phrase_tokens(phrases: Iterable[str]) -> list[tuple[str, ...]]:
    return [t for t in (tokenize(p) for p in phrases) if t]


def _spans(tokens: tuple[str, ...], phrases: list[tuple[str, ...]]) -> list[tuple[int, int]]:
    """(start, end) token positions of every phrase found inside the utterance."""
    found = []
    for phrase in phrases:
        width = len(phrase)
        for i in range(len(tokens) - width + 1):
            if tokens[i:i + width] == phrase:
                found.append((i, i + width))
    return found


def _fix_single_word(word: str, fuzzy_vocab: list[str]) -> str:
    if word in _SINGLE_WORD_FIXES:
        return _SINGLE_WORD_FIXES[word]
    if len(word) >= 3 and word not in fuzzy_vocab:
        close = difflib.get_close_matches(word, fuzzy_vocab, n=1, cutoff=_FUZZY_CUTOFF)
        if close:
            return close[0]
    return word


_BASE_VOCAB = sorted({p for p in YES_PHRASES | NO_PHRASES if " " not in p and len(p) >= 3 and p.isascii()})
_CJK_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


def _cjk_decision(token: str, yes_phrases: set[str], no_phrases: set[str]) -> str | None:
    """Japanese has no spaces: 'はいお願いします' is one token, so look at how it starts or what it contains."""
    if not _CJK_RE.search(token) or len(token) > 14:
        return None
    says_no = any(p in token for p in no_phrases if _CJK_RE.search(p))
    says_yes = any(token.startswith(p) for p in yes_phrases if _CJK_RE.search(p))
    if says_yes and not says_no:
        return YES
    if says_no and not says_yes:
        return NO
    return None


def phrases_for(kind: str) -> tuple[set[str], set[str]]:
    yes = set(YES_PHRASES)
    if kind == KIND_SEND:
        yes |= SEND_EXTRA
    elif kind == KIND_CALL:
        yes |= CALL_EXTRA
    return yes, set(NO_PHRASES)


def classify_one(text: str, kind: str = KIND_ACTION) -> str | None:
    """YES, NO, or None when the text is unclear, contradictory or too long to be an answer."""
    tokens = tokenize(text)
    if not tokens or len(tokens) > MAX_ANSWER_TOKENS:
        return None
    if len(tokens) == 1:
        tokens = (_fix_single_word(tokens[0], _BASE_VOCAB),)
    yes_phrases, no_phrases = phrases_for(kind)
    if len(tokens) == 1:
        cjk = _cjk_decision(tokens[0], yes_phrases, no_phrases)
        if cjk:
            return cjk
    positive = _spans(tokens, _phrase_tokens(yes_phrases))
    negative = _spans(tokens, _phrase_tokens(no_phrases))
    # "do not send" / "do not do it": the negative phrase swallows the positive words inside it
    positive = [p for p in positive if not any(n[0] <= p[0] and p[1] <= n[1] for n in negative)]
    if positive and not negative:
        return YES
    if negative and not positive:
        return NO
    return None


def classify_confirmation(candidates: Iterable[str], kind: str = KIND_ACTION) -> str | None:
    """Decide from ranked speech-recognition alternatives (best first).

    The best alternative wins if it is clear, unless more of the other alternatives disagree with it.
    If it is unclear, the other alternatives vote; a tie means "unclear" so the question is asked again.
    """
    texts = [c for c in candidates if isinstance(c, str) and c.strip()]
    if not texts:
        return None
    votes = [classify_one(t, kind) for t in texts]
    top = votes[0]
    others = [v for v in votes[1:] if v]
    if top:
        opposite = [v for v in others if v != top]
        same = [v for v in others if v == top]
        return None if len(opposite) > len(same) else top
    if not others:
        return None
    yes_count, no_count = others.count(YES), others.count(NO)
    if yes_count == no_count:
        return None
    return YES if yes_count > no_count else NO


def explain(candidates: Iterable[str], kind: str = KIND_ACTION) -> str:
    """One debug line: what was heard and what LEAF decided."""
    texts = [c for c in candidates if isinstance(c, str)]
    return f"heard {texts!r} as {kind} answer -> {classify_confirmation(texts, kind) or 'unclear'}"
