import re
import unicodedata


CJK_RANGES = (
    (0x3040, 0x30FF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xAC00, 0xD7AF),
    (0xF900, 0xFAFF),
    (0x20000, 0x2FA1F),
)

ENGLISH_STOPWORDS = frozenset({
    "a", "about", "above", "after", "again", "all", "am", "an", "and", "any", "are", "as", "at",
    "be", "because", "been", "before", "being", "below", "between", "both", "but", "by", "can",
    "could", "did", "do", "does", "doing", "done", "down", "during", "each", "few", "for", "from",
    "further", "had", "has", "have", "having", "he", "her", "here", "hers", "him", "his", "how",
    "i", "if", "in", "into", "is", "it", "its", "just", "me", "more", "most", "my", "no", "nor",
    "not", "of", "off", "on", "once", "only", "or", "other", "our", "ours", "out", "over", "own",
    "please", "same", "she", "should", "so", "some", "such", "than", "that", "the", "their",
    "theirs", "them", "then", "there", "these", "they", "this", "those", "through", "to", "too",
    "under", "until", "up", "very", "was", "we", "were", "what", "when", "where", "which", "while",
    "who", "whom", "why", "will", "with", "would", "you", "your", "yours",
})

CJK_PARTICLES = frozenset(
    "的了呢吗吧啊呀哦嘛是在和与及或把被这那哪谁个们我你他她它怎什么"
)

CJK_STOP_BIGRAMS = frozenset({
    "什么", "怎么", "怎样", "如何", "请问", "是否", "可以", "这个", "那个", "哪些", "哪个",
    "告诉", "帮我", "我想", "想问", "一下", "关于", "为什么", "是不是", "能不能", "有哪些",
    "有什么", "怎么样", "哪里", "多少", "几个", "一些", "这种", "那种", "以及", "或者",
})


def is_cjk(character: str) -> bool:
    codepoint = ord(character)
    return any(start <= codepoint <= end for start, end in CJK_RANGES)


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text)).casefold()


def stem_word(word: str) -> str:
    if len(word) <= 3 or not word.isalpha():
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "shes", "ches", "xes", "zes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    normalized = normalize_text(text)
    tokens: list[str] = []
    cjk_run: list[str] = []
    word_run: list[str] = []

    def flush_cjk() -> None:
        if not cjk_run:
            return
        for character in cjk_run:
            tokens.append(character)
        for index in range(len(cjk_run) - 1):
            tokens.append(cjk_run[index] + cjk_run[index + 1])
        cjk_run.clear()

    def flush_word() -> None:
        if word_run:
            raw_word = "".join(word_run)
            tokens.append(raw_word if raw_word in ENGLISH_STOPWORDS else stem_word(raw_word))
            word_run.clear()

    for character in normalized:
        if is_cjk(character):
            flush_word()
            cjk_run.append(character)
        elif character.isalnum() or character == "_":
            flush_cjk()
            word_run.append(character)
        else:
            flush_cjk()
            flush_word()
    flush_cjk()
    flush_word()
    return tokens


def query_tokens(text: str, limit: int = 64) -> list[str]:
    normalized = normalize_text(text)
    result: list[str] = []
    seen: set[str] = set()

    def add(token: str) -> None:
        if token and token not in seen and len(result) < limit:
            seen.add(token)
            result.append(token)

    word_run: list[str] = []
    cjk_run: list[str] = []

    def flush_word() -> None:
        if not word_run:
            return
        raw_word = "".join(word_run)
        token = stem_word(raw_word)
        word_run.clear()
        if raw_word in ENGLISH_STOPWORDS:
            return
        if len(token) == 1 and not token.isdigit():
            return
        add(token)

    def flush_cjk() -> None:
        if not cjk_run:
            return
        run = "".join(cjk_run)
        cjk_run.clear()
        if len(run) == 1:
            if run not in CJK_PARTICLES:
                add(run)
            return
        bigrams = [run[index : index + 2] for index in range(len(run) - 1)]
        kept = [
            bigram
            for bigram in bigrams
            if bigram not in CJK_STOP_BIGRAMS and not any(character in CJK_PARTICLES for character in bigram)
        ]
        if kept:
            for bigram in kept:
                add(bigram)
            return
        for character in run:
            if character not in CJK_PARTICLES:
                add(character)

    for character in normalized:
        if is_cjk(character):
            flush_word()
            cjk_run.append(character)
        elif character.isalnum() or character == "_":
            flush_cjk()
            word_run.append(character)
        else:
            flush_cjk()
            flush_word()
    flush_cjk()
    flush_word()
    if result:
        return result
    for token in tokenize(text):
        if token in seen:
            continue
        seen.add(token)
        result.append(token)
        if len(result) >= limit:
            break
    return result


def fts_query(text: str, limit: int = 64) -> str:
    tokens = query_tokens(text, limit=limit)
    return " OR ".join('"' + token.replace('"', '""') + '"' for token in tokens)


def like_terms(text: str, limit: int = 16) -> list[str]:
    normalized = normalize_text(text)
    terms: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        if term and term not in seen and len(terms) < limit:
            seen.add(term)
            terms.append(term)

    for match in re.finditer(r"[^\W_]+|_", normalized, flags=re.UNICODE):
        chunk = match.group(0)
        if all(is_cjk(character) for character in chunk):
            if len(chunk) == 1:
                add(chunk)
            else:
                for index in range(len(chunk) - 1):
                    add(chunk[index : index + 2])
        else:
            add(chunk)
    return terms
