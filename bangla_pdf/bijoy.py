"""Unicode Bangla <-> Bijoy (SutonnyMJ) codes.

Bijoy fonts put Bangla shapes on Latin character codes and store them in the order they are
seen, so the vowel signs i, e and oi come before their letters and reph comes after them.
"""

import re
import unicodedata

HASANTA = "্"
REPH = "র" + HASANTA
JOINERS = "\u200c\u200d"

# The first Bijoy spelling of each entry is used for writing; the rest are only read.
_LETTERS = {
    "অ": "A", "আ": "Av", "ই": "B", "ঈ": "C", "উ": "D", "ঊ": "E", "ঋ": "F", "এ": "G", "ঐ": "H", "ও": "I", "ঔ": "J",
    "ক": "K", "খ": "L", "গ": "M", "ঘ": "N", "ঙ": "O", "চ": "P", "ছ": "Q", "জ": "R", "ঝ": "S", "ঞ": "T",
    "ট": "U", "ঠ": "V", "ড": "W", "ঢ": "X", "ণ": "Y", "ত": "Z", "থ": "_", "দ": "`", "ধ": "a", "ন": "b",
    "প": "c", "ফ": "d", "ব": "e", "ভ": "f", "ম": "g", "য": "h", "র": "i", "ল": "j", "শ": "k", "ষ": "l",
    "স": "m", "হ": "n", "ড়": "o", "ঢ়": "p", "য়": "q", "ৎ": "r", "ং": "s", "ঃ": "t", "ঁ": "u",
    "০": "0", "১": "1", "২": "2", "৩": "3", "৪": "4", "৫": "5", "৬": "6", "৭": "7", "৮": "8", "৯": "9",
    "।": "|", "৳": "$",
}

_CONJUNCTS: dict[str, tuple[str, ...]] = {
    "ক্ক": ("°",), "ক্ট": ("±",), "ক্ত": ("³",), "ক্ব": ("K¡",), "ক্র": ("µ",), "ক্ল": ("K¬",), "ক্ষ": ("¶", "ÿ"),
    "ক্স": ("·",), "গু": ("¸",), "গ্ধ": ("»",), "গ্ন": ("Mœ",), "গ্ম": ("M¥",), "গ্ল": ("M\u00ad", "Mø"),
    "গ্র": ("MÖ",), "ঙ্ক": ("¼",), "ঙ্ক্ষ": ("•¶", "•ÿ"), "ঙ্খ": ("•L",), "ঙ্গ": ("½",), "ঙ্ঘ": ("•N",),
    "চ্চ": ("”P",), "চ্ছ": ("”Q",), "চ্ছ্ব": ("”Q¡",), "চ্ঞ": ("”T",), "জ্জ": ("¾",), "জ্জ্ব": ("¾¡",),
    "জ্ঝ": ("À",), "জ্ঞ": ("Á",), "জ্ব": ("R¡",), "ঞ্চ": ("Â",), "ঞ্ছ": ("Ã",), "ঞ্জ": ("Ä",), "ঞ্ঝ": ("Å",),
    "ট্ট": ("Æ",), "ট্ব": ("U¡",), "ট্ম": ("U¥",), "ড্ড": ("Ç",), "ণ্ট": ("È",), "ণ্ঠ": ("É",), "ণ্ড": ("Ê",),
    "ণ্ব": ("Y^",), "ণ্ণ": ("Yœ",), "ত্ত": ("Ë",), "ত্ত্ব": ("Ë¡",), "ত্থ": ("Ì",), "ত্ন": ("Zœ",), "ত্ম": ("Z¥",),
    "ত্ব": ("Z¡",), "ত্র": ("Î",), "থ্ব": ("_¡",), "দ্গ": ("˜M",), "দ্ঘ": ("˜N",), "দ্দ": ("Ï",), "দ্ধ": ("×",),
    "দ্ব": ("Ø", "˜¡"), "দ্ভ": ("™¢",), "দ্ম": ("Ù",), "ধ্ব": ("aŸ",), "ধ্ম": ("a¥",), "ন্ট": ("›U",),
    "ন্ঠ": ("Ú",), "ন্ড": ("Û",), "ন্ত": ("šÍ", "š—"), "ন্তু": ("š‘",), "ন্ত্ব": ("šÍ¡", "š—¡"), "ন্ত্র": ("š¿",),
    "ন্থ": ("š’",), "ন্দ": ("›`",), "ন্দ্ব": ("›Ø",), "ন্ধ": ("Ü",), "ন্ন": ("bœ",), "ন্ব": ("š^",), "ন্ম": ("b¥",),
    "ন্স": ("Ý",), "প্ট": ("Þ",), "প্ত": ("ß",), "প্ন": ("cœ",), "প্প": ("à",), "প্ল": ("cø", "c\u00ad"),
    "প্স": ("á",), "প্র": ("cÖ",), "ফ্ল": ("d¬",), "ফ্র": ("d«",), "ব্জ": ("â",), "ব্দ": ("ã",), "ব্ধ": ("ä",),
    "ব্ব": ("eŸ",), "ব্ল": ("e\u00ad", "eø"), "ভ্র": ("å",), "ম্ন": ("gœ",), "ম্প": ("¤ú",), "ম্প্র": ("¤cÖ",),
    "ম্ফ": ("ç",), "ম্ব": ("¤^",), "ম্ব্র": ("¤eª",), "ম্ভ": ("¤¢",), "ম্ভ্র": ("¤£",), "ম্ম": ("¤§",),
    "ম্ল": ("¤\u00ad",), "রু": ("iæ", "i“"), "রূ": ("iƒ",), "ল্ক": ("é",), "ল্গ": ("ê",), "ল্ট": ("ë",),
    "ল্ড": ("ì",), "ল্প": ("í",), "ল্ফ": ("î",), "ল্ব": ("j¦",), "ল্ম": ("j¥",), "ল্ল": ("jø",), "শু": ("ï",),
    "শ্চ": ("ð",), "শ্ছ": ("ñ",), "শ্ন": ("kœ",), "শ্ব": ("k¦",), "শ্ম": ("k¥",), "শ্ল": ("kø", "k\u00ad"),
    "শ্র": ("kÖ",), "ষ্ক": ("®‹",), "ষ্ক্র": ("®Œ",), "ষ্ট": ("ó",), "ষ্ঠ": ("ô",), "ষ্ণ": ("ò",), "ষ্প": ("®ú",),
    "ষ্ফ": ("õ",), "ষ্ম": ("®§",), "স্ক": ("¯‹",), "স্ক্র": ("¯Œ",), "স্ট": ("÷",), "স্খ": ("ö",),
    "স্ত": ("¯Í", "¯—"), "স্তু": ("¯‘",), "স্ত্র": ("¯¿",), "স্থ": ("¯’",), "স্ন": ("mœ",), "স্প": ("¯ú",),
    "স্প্র": ("¯cÖ",), "স্ফ": ("ù",), "স্ব": ("¯^",), "স্ম": ("¯§",), "স্ল": ("¯\u00ad",), "হু": ("û",),
    "হৃ": ("ü",), "হ্ণ": ("nè",), "হ্ন": ("ý",), "হ্ম": ("þ",), "হ্ল": ("n¬",),
}

# Shapes that hang on the letter before them.
_ENDINGS: dict[str, tuple[str, ...]] = {
    "্র": ("ª", "Ö", "«"), "্য": ("¨",), "্ব": ("¡", "^", "¦", "Ÿ"), "্ম": ("¥", "§"), "্ন": ("œ",),
    "্ল": ("¬", "ø", "\u00ad"), "্ত": ("Í", "—"), "্থ": ("’",), "্প": ("ú",), "্ভ": ("¢",), "্ক": ("‹",),
    HASANTA: ("&",),
}
# Half shapes that lean on the letter after them; only met when reading.
_HALVES = {"•": "ঙ্", "”": "চ্", "˜": "দ্", "™": "দ্", "š": "ন্", "›": "ন্", "¤": "ম্", "®": "ষ্", "¯": "স্"}
_VOWEL_SIGNS: dict[str, tuple[str, ...]] = {
    "া": ("v",), "ী": ("x",), "ু": ("y", "z", "æ", "“", "‘"), "ূ": ("~", "ƒ", "‚"), "ৃ": ("…", "„"), "ৗ": ("Š",),
}
_PUNCTUATION = {"–": "Ñ", "—": "Ñ", "“": "Ò", "”": "Ó", "‘": "Ô", "’": "Õ"}
# Signs on these codes are the same in a Bijoy font.
_SAME = set(" !\"#%'()*+,-./:;<=>?@[\\]{}")

# Private markers for signs that are stored out of spoken order.
_MARK_I, _MARK_E, _MARK_OI, _MARK_REPH = "\ue000", "\ue001", "\ue002", "\ue003"
_READ_MARKERS = {"w": _MARK_I, "†": _MARK_E, "‡": _MARK_E, "ˆ": _MARK_OI, "‰": _MARK_OI, "©": _MARK_REPH}


_ONE_CHARACTER = {"\u09a1\u09bc": "\u09dc", "\u09a2\u09bc": "\u09dd", "\u09af\u09bc": "\u09df"}


def compose_dotted_letters(text: str) -> str:
    """Use the encoded single letters for Bangla ড়, ঢ় and য়."""
    for split, whole in _ONE_CHARACTER.items():
        text = text.replace(split, whole)
    return text


def _nfc(text: str) -> str:
    # NFC keeps the letters with a dot below as two characters, so every comparison sees one spelling.
    return unicodedata.normalize("NFC", text)


_WRITE = {_nfc(key): value for key, value in _LETTERS.items()}
_WRITE |= {_nfc(key): values[0] for key, values in _CONJUNCTS.items()}
_WRITE |= {_nfc(key): values[0] for key, values in _ENDINGS.items()}
_WRITE_LENGTHS = sorted({len(key) for key in _WRITE}, reverse=True)

_READ: dict[str, str] = {code: _nfc(letter) for letter, code in _LETTERS.items()}
_READ |= {code: letter for letter, codes in _VOWEL_SIGNS.items() for code in codes}
_READ |= {code: letter for letter, codes in _ENDINGS.items() for code in codes}
_READ |= _HALVES
_READ |= {"Ñ": "–", "Ò": "“", "Ó": "”", "Ô": "‘", "Õ": "’"}
_READ |= {code: _nfc(letter) for letter, codes in _CONJUNCTS.items() for code in codes}
_READ |= {"i¨": "র\u200c্য"} | _READ_MARKERS
_READ_LENGTHS = sorted({len(key) for key in _READ}, reverse=True)

_CONSONANT = "(?:[\u0995-\u09b9\u09ce]\u09bc?)"
_CLUSTER = f"{_CONSONANT}(?:[{JOINERS}]?{HASANTA}[{JOINERS}]?{_CONSONANT})*"
_SPOKEN_CLUSTER = re.compile(
    f"(?P<reph>{REPH}(?={_CONSONANT}))?(?P<body>{_CLUSTER}{HASANTA}?)(?P<vowel>[\u09be-\u09c4\u09c7\u09c8\u09cb\u09cc]?)"
)
_SEEN_CLUSTER = re.compile(
    f"(?P<before>[{_MARK_I}{_MARK_E}{_MARK_OI}]?)(?P<body>{_CLUSTER})(?P<reph>{_MARK_REPH}?)(?P<end>(?:{HASANTA}{_CONSONANT})*)"
    f"(?P<late_reph>{_MARK_REPH}?)(?P<after>[\u09be\u09d7]?)"
)


class UnsupportedText(ValueError):
    """Some characters have no place in a Bijoy font."""

    def __init__(self, characters: list[str]) -> None:
        super().__init__("Not available in a Bijoy font: " + " ".join(characters))
        self.characters = characters


def _write_body(body: str, unknown: list[str]) -> str:
    written, position = "", 0
    while position < len(body):
        for length in _WRITE_LENGTHS:
            part = body[position:position + length]
            if len(part) == length and part in _WRITE:
                written += _WRITE[part]
                position += length
                break
        else:
            if body[position] not in JOINERS:
                unknown.append(body[position])
            position += 1
    return written


def _write_cluster(match: re.Match, at_word_start: bool, unknown: list[str]) -> str:
    body, vowel = match["body"], match["vowel"]
    # "র" + joiner + "্য" is a full letter with a tail, not a reph.
    body = re.sub(f"র[{JOINERS}]{HASANTA}য", "\ue010", body)
    body = body.translate({ord(joiner): None for joiner in JOINERS})
    before = after = ""
    if vowel == "ি":
        before = "w"
    elif vowel in ("ে", "ো", "ৌ") and vowel:
        before = "†" if at_word_start else "‡"
        after = {"ে": "", "ো": "v", "ৌ": "Š"}[vowel]
    elif vowel == "ৈ":
        before = "ˆ" if at_word_start else "‰"
    elif vowel and body + vowel in _WRITE and not match["reph"]:
        return _WRITE[body + vowel]  # a joined shape such as "রু" or "হৃ"
    elif vowel:
        after = _VOWEL_SIGNS[vowel][0]
        if body.endswith("্র"):
            after = {"ু": "æ", "ূ": "ƒ"}.get(vowel, after)
    written = "".join("i¨" if part == "\ue010" else _write_body(part, unknown) for part in re.split("(\ue010)", body))
    return before + written + ("©" if match["reph"] else "") + after


def to_bijoy(text: str) -> str:
    text = _nfc(text)
    unknown: list[str] = []
    written, position = "", 0
    while position < len(text):
        character = text[position]
        match = _SPOKEN_CLUSTER.match(text, position)
        if match:
            at_word_start = position == 0 or not "\u0980" <= text[position - 1] <= "\u09ff"
            written += _write_cluster(match, at_word_start, unknown)
            position = match.end()
            continue
        if character in _WRITE:
            written += _WRITE[character]
        elif character in _VOWEL_SIGNS:
            written += _VOWEL_SIGNS[character][0]
        elif character in _PUNCTUATION:
            written += _PUNCTUATION[character]
        elif character in _SAME:
            written += character
        elif character not in JOINERS:
            unknown.append(character)
        position += 1
    if unknown:
        raise UnsupportedText(list(dict.fromkeys(unknown)))
    return written


def _spoken_order(match: re.Match) -> str:
    vowel = {_MARK_I: "ি", _MARK_E: "ে", _MARK_OI: "ৈ", "": ""}[match["before"]]
    after = match["after"]
    if vowel == "ে" and after:
        vowel, after = {"া": "ো", "ৗ": "ৌ"}[after], ""
    reph = REPH if match["reph"] or match["late_reph"] else ""
    return reph + match["body"] + match["end"] + vowel + after


def to_unicode(text: str) -> str:
    seen, position = "", 0
    while position < len(text):
        for length in _READ_LENGTHS:
            part = text[position:position + length]
            if len(part) == length and part in _READ:
                seen += _READ[part]
                position += length
                break
        else:
            seen += text[position]
            position += 1
    spoken = _SEEN_CLUSTER.sub(_spoken_order, seen)
    leftovers = {_MARK_I: "ি", _MARK_E: "ে", _MARK_OI: "ৈ", _MARK_REPH: REPH}
    text = _nfc("".join(leftovers.get(character, character) for character in spoken))
    return compose_dotted_letters(text)
