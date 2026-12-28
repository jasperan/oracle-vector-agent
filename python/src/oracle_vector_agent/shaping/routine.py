"""Recognize the routine lines of installers, builds, and transfers.

Agents chain commands (``cd api && npm ci && npm test``), so a filter chosen by
the name of the command would miss most of what they run. These rules look at
the lines instead. Each one describes a whole line that a well-known tool prints
for every package, layer, or file, and that says only that a step went as usual.
A line that reports a problem is not routine: ``checking for OpenSSL... no``.
"""
from __future__ import annotations

import re

from .signals import STOP_WORDS

# Fewer lines than this are not worth a marker, and may be the news.
MIN_LINES = 3

# What wraps a line of another tool: a BuildKit step with its clock, the time in
# a GitHub Actions log, or the service name of Docker Compose.
_WRAPPER_RE = re.compile(
    r"#\d+ \d+\.\d+ |"
    r"\ufeff?\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z |"
    r"[\w.-]+-\d+ +\| "
)

_CONTAINER = "container notes"
_DEPRECATIONS = "deprecation notices"
_NOTICES = "notices"
_PROGRESS = "progress lines"

# (what the lines are, as a marker names them; the whole line)
_RULES: tuple[tuple[str, str], ...] = (
    (
        "downloads",
        r"\s*(?:Collecting|Obtaining) \S+(?: ?[;(].*)?|"
        r"\s*(?:Downloading|Downloaded|Using cached) \S+(?: v\S+)?(?: \(.*\))?|"
        r"\s*Downloading crates \.\.\.|"
        r"(?:Get|Hit|Ign):\d+ \S+ .*|"
        r"(?:\[INFO\] )?Download(?:ing|ed) from \S+: http.*|Download https?://\S+|"
        r"go: downloading \S+ \S+|# get https?://\S+.*|"
        r"\s*(?:Preparing metadata \([\w.]+\)|Installing build dependencies|Getting requirements to build wheel|"
        r"Building wheel for \S+ \([\w.]+\)): (?:started|finished with status 'done')|"
        r"Installing collected packages: .*",
    ),
    ("packages already there", r"Requirement already satisfied: .*|\S+ is already the newest version \(.*\)\.?"),
    (
        "transfer steps",
        r"(?:remote: )?(?:Enumerating|Counting|Compressing|Receiving|Unpacking|Writing) objects: .*|"
        r"(?:remote: )?Resolving deltas: .*|Updating files: .*|Filtering content: .*|remote: Total \d+ .*|"
        r"Delta compression using .*|"
        r"\s*\d+[KM][ .,]+\d+%.*",
    ),
    (
        "layer steps",
        r"[0-9a-f]{12}: (?:Pulling fs layer|Waiting|Downloading|Verifying Checksum|Download complete|Extracting|"
        r"Pull complete|Already exists|Preparing|Pushing|Pushed|Layer already exists|Mounted from).*|"
        r"#\d+ (?:\[internal\] .*|sha256:\S+ .*|extracting sha256:.*|resolve \S+.*|transferring .*|DONE [\d.]+s|CACHED|\.\.\.|"
        r"exporting .*|writing image .*|naming to .*|unpacking to .*|preparing .*)",
    ),
    (
        "compile steps",
        r"\s*(?:Compiling|Checking|Fresh|Dirty|Documenting) \S+ v\S+(?: \(.*\))?|"
        r"\[ *\d+%\] (?:Building|Linking|Generating|Built target|Scanning|Automatic) .*|"
        r"\[\d+/\d+\] (?:Building|Linking|Compiling|Generating|Scanning|Re-checking|CC|CXX|LD|AR|AS)\b.*|"
        r"\s+(?:HOST)?(?:CC|CXX|LD|AR|AS|LINK|INSTALL|GEN|OBJCOPY|MKDEP)(?: \[M\])?\s+\S+|"
        r"(?:\S*/)?(?:gcc|g\+\+|cc|c\+\+|clang|clang\+\+)(?:-\d+)? -.*|(?:\S*/)?(?:ar|ranlib) \S*\s*\S+\.a\b.*|"
        r"libtool: (?:compile|link): .*|"
        r"make(?:\[\d+\])?: (?:Entering|Leaving) directory .*|"
        r"> Task :\S+(?: (?:UP-TO-DATE|NO-SOURCE|FROM-CACHE|SKIPPED))?",
    ),
    (
        "configure checks",
        # Only with a good result. `no`, `none`, `disabled` and the like are news.
        r"checking .*\.\.\. (?:\(cached\) )?(?:yes|ok|found|done|none needed|\w*(?:gcc|g\+\+|cc|clang)|ar|ranlib|strip|nm|sed|"
        r"grep|[gmn]awk|dlopen|dlltool|objdump|GNU|ELF|[^\s.]*[/\d.-]\S*(?: -\S+)*)|config\.status: creating .*|"
        r"-- (?:Looking for|Performing Test|Check for working|Checking|Detecting) (?:(?! - ).)*(?: - (?:found|done|yes|works|Success)\b.*)?|"
        r"-- Check for working .* - skipped",
    ),
    (
        "unpacked packages",
        r"Selecting previously unselected package .*|Preparing to unpack .*|Unpacking \S+ .*\.\.\.|"
        r"Setting up \S+ \(.*\) \.\.\.|Processing triggers for .*|\(Reading database \.\.\..*|"
        r"update-alternatives: using .*|Created symlink .*|Preconfiguring packages \.\.\.",
    ),
    (
        # What every install in a container says.
        _CONTAINER,
        r"invoke-rc\.d: could not determine current runlevel|debconf: (?:delaying package configuration.*|"
        r"unable to initialize frontend: \w+|falling back to frontend: \w+|\(.*\))",
    ),
    (
        "package manager steps",
        r"(?:Reading package lists|Building dependency tree|Reading state information)\.\.\.(?: Done)?",
    ),
    ("new tags", r" \* \[new tag\] .*"),
    ("installed packages", r" [+~] \S+==\S+.*|\s*(?:Adding|Locking) \S+ v\S+(?: \(.*\))?"),
    (_DEPRECATIONS, r"npm (?:warn|WARN) deprecated\b.*"),
    (
        _NOTICES,
        r"\d+ packages are looking for funding|\s*run `npm fund` for details|npm notice(?: (?:New \w+ version of npm available|Changelog:|To update run:).*)?|\[notice\] (?:A new release of pip|To update, run:).*|"
        r"WARNING: Running pip as the 'root' user can result in broken permissions.*",
    ),
    ("refresh steps", r"\S+: (?:(?:Refreshing state|Reading|Still \w+)\.\.\.(?: \[.*\])?|Read complete after \S+(?: \[.*\])?)"),
    ("plugin steps", r"\[INFO\]\s*|\[INFO\] -+(?:< .* >-+|\[ \w+ \]-+)?|\[INFO\] --- .* ---"),
    ("workflow marks", r"##\[(?:endgroup|section)\].*|##\[group\]Run actions/\S+"),
    ("passed hooks", r"[^.]+(?:\.[^.]+)*\.{6,}(?:Passed|\(no files to check\)Skipped)"),
    (_PROGRESS, r"Progress \(\d+\): .*|Progress: resolved .*"),
)
_LABELS = [label for label, _ in _RULES]
_ROUTINE_RE = re.compile("|".join(f"(?P<r{i}>(?:{rule})$)" for i, (_, rule) in enumerate(_RULES)))
# A line that reports a problem is news, whatever it starts with.
_NEWS_RE = re.compile(
    r"(?<![\w-])(?:not|fail(?:ed|ure|s)?|denied|locked|unable|unavailable|errors?|warnings?|missing|cannot|unsupported|"
    r"insecure|refused|aborted|timed out|partial|corrupt(?:ed)?)(?![\w-])|\.\.\. no$|^> Task :\S*test\S* (?:SKIPPED|NO-SOURCE)$",
    re.IGNORECASE,
)
# These always say that something is not supported any more. Only a danger is news.
_DANGER_RE = re.compile(r"vulnerab|securit|critical|exploit|malicious|compromised|CVE-", re.IGNORECASE)
# A bar alone may be a chart or the border of a table, and words after it, such as
# `loss=0.31`, may be what the program is for. Progress is a rate and nothing else.
_BAR_RE = re.compile(r"[█▓▒░━╸▰▱■⣿⠿]{4,}|\d%\|[^|]*\||\[[=#>\-. ]{8,}\]")
_RATE_RE = re.compile(r"/s\b|s/it|\beta\b|\d:\d\d|^\s*\d+/\d+|^\s*\d+(?:\.\d+)?%\s*$")
_RESULT_RE = re.compile(r"=|(?<!\w)(?:nan|inf)(?!\w)", re.IGNORECASE)
_COUNTS_RE = re.compile(r"[\d\s.,:%|<>/?\[\]()•·+~█▓▒░━╸▰▱■▏▎▍▌▋▊▉-]+|\w+/s\b|[kKMGT]?i?B(?![a-z])|s/it|eta|it\b|done\b")
# apt names every package once more before it starts. Lists of packages that it
# removes, holds back, or cannot install are news, and so are the counts.
_LIST_RE = re.compile(r"The following (?:additional|NEW) packages will be installed:|(?:Suggested|Recommended) packages:")
_LISTED = "listed packages"


def _is_progress(line: str) -> bool:
    bar = _BAR_RE.search(line)
    if not bar:
        return False
    before, after = line[: bar.start()], line[bar.end() :]
    # `loss=nan: 100%|███|` is a result. A bar without a rate may show how full a disk is.
    if _RESULT_RE.search(before) or not (_RATE_RE.search(after) or bar.group(0).endswith("|")):
        return False
    return not _COUNTS_RE.sub("", after)


def _is_news(line: str, label: str) -> bool:
    if label in (_CONTAINER, _NOTICES):
        return False
    return (_DANGER_RE if label == _DEPRECATIONS else _NEWS_RE).search(line) is not None


# `react@18`, `'pandas==2.2.0'` and `-y` hold one name, one name, and none.
_ARGUMENT_RE = re.compile(r"(?<![\w./@-])[@\w][\w./@-]*?(?=@\d|[=<>~^\[]|[^\w./@-]|$)")
_MIN_NAME = 2
# A word in more lines than this is about the work itself, such as "downloading".
_COMMON = 12


def _named(lines: list[str], found: dict[int, str], asked: str) -> set[int]:
    """The last line about each package that the command or the question names."""
    texts = {index: lines[index].lower() for index, label in found.items() if label}
    kept = set()
    names = {match.group(0).lower() for match in _ARGUMENT_RE.finditer(asked)}
    for name in names.union(*(name.split("/") for name in names)):
        if len(name) < _MIN_NAME or name in STOP_WORDS:
            continue
        whole = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])")
        about = [index for index, text in texts.items() if name in text and whole.search(text)]
        if 0 < len(about) <= _COMMON:
            kept.add(about[-1])
    return kept


def routine_lines(lines: list[str], asked: str = "") -> dict[int, str]:
    """Map the index of every routine line to what it is.

    Empty lines next to routine ones go with them, under an empty name. A line
    about something that was ``asked`` for by name is not routine.
    """
    found: dict[int, str] = {}
    blank: list[int] = []
    in_list = False
    label = ""
    for index, line in enumerate(lines):
        wrapper = _WRAPPER_RE.match(line)
        start = wrapper.end() if wrapper else 0
        if not line[start:].strip():
            blank.append(index)
            if label:
                found[index] = ""
            continue
        if _LIST_RE.match(line, start):
            in_list = True
            label = _LISTED
        elif in_list and line.startswith("  ", start):
            label = _LISTED
        else:
            in_list = False
            match = _ROUTINE_RE.match(line) or (_ROUTINE_RE.match(line, start) if start else None)
            label = _LABELS[int(match.lastgroup[1:])] if match else ""  # type: ignore[index]
            if not label and _is_progress(line):
                label = _PROGRESS
            if label and _is_news(line, label):
                label = ""
        if label:
            found.update(dict.fromkeys(blank, ""))
            found[index] = label
        blank = []
    if sum(map(bool, found.values())) < MIN_LINES:
        return {}
    for index in _named(lines, found, asked):
        del found[index]
    return found
