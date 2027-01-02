import re

_SEP = r"[ ._\-']*"
_VERSIONS = [(label, re.compile(rf"(?<![a-z]){pattern}(?![a-z])", re.I)) for label, pattern in (
    ("Encore", "encore"),
    ("Superfan Episode", f"superfan(?:{_SEP}episodes?)?"),
    ("Extended Cut", f"(?:extended(?:{_SEP}(?:cut|edition|version))?|ext{_SEP}cut)"),
    ("Director's Cut", f"director{_SEP}s?{_SEP}cut"),
    ("Final Cut", f"final{_SEP}cut"),
    ("Ultimate Edition", f"ultimate{_SEP}(?:cut|edition)"),
    ("Special Edition", f"special{_SEP}edition"),
    ("Unrated", "unrated"),
    ("Uncut", "uncut"),
)]


def version_label(names, titles=()) -> str:
    text = " | ".join(re.sub(r"[._]+", " ", n) for n in names if n)
    for t in titles:
        words = re.findall(r"\w+", t or "")
        if words:
            text = re.sub(r"\W+".join(words), " ", text, flags=re.I)
    return " · ".join(label for label, pattern in _VERSIONS if pattern.search(text))


_FIELD = {"Encore": "Encore Edition", "Superfan Episode": "Superfan Edition",
          "Extended Cut": "Extended Edition"}


def version_editions(name: str) -> list[str]:
    text = re.sub(r"[._]+", " ", name)
    return [_FIELD.get(label, label) for label, pattern in _VERSIONS if pattern.search(text)]
