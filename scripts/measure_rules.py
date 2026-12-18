"""Opt-in measurement of the `check` rules over agent folders. Reads only; writes nothing.

Usage: uv run python scripts/measure_rules.py FOLDER [FOLDER ...]

Prints counts and distributions only, never agent text. The agents of all folders are checked
together, as `agentcellar check` does. Thresholds in `quality_rules.py` come from these numbers.
"""

import sys
from collections import Counter
from pathlib import Path

from agentcellar.models import Agent
from agentcellar.quality import build_report, jaccard
from agentcellar.retrieval import GENERIC_TERMS, tokenize
from agentcellar.sources import Source, detect_platform, scan_source

BUCKETS = (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 1.01)


def _pct(part: int, whole: int) -> str:
    return f"{part} ({100 * part // max(whole, 1)}%)"


def _histogram(values: list[float]) -> str:
    low = 0.0
    parts = []
    for high in BUCKETS:
        parts.append(f"[{low:.1f},{min(high, 1.0):.1f}) {sum(low <= v < high for v in values)}")
        low = high
    return "; ".join(parts)


def main(folders: list[str]) -> int:
    agents: list[Agent] = []
    for folder in folders:
        path = Path(folder).expanduser().resolve()
        found, _ = scan_source(Source(str(path), detect_platform(path)))
        print(f"{len(found):4d} agents read from folder #{folders.index(folder) + 1}")
        agents += found
    report = build_report(agents, [], None, [], False)
    total = len(report.agents)
    fired: Counter[str] = Counter()
    for a in report.agents:
        for rule in {f.rule.id for f in a.findings}:
            fired[rule] += 1
    print(f"agents checked: {total}")
    for rule, count in sorted(fired.items()):
        print(f"  {rule}: fires on {_pct(count, total)} agents")
    involved = {(p.first_path, p.second_path) for p in report.pairs}
    members = {path for pair in involved for path in pair}
    print(f"Q06 pairs: {len(report.pairs)}; agents in a pair: {_pct(len(members), total)}")
    words = [
        len(set(tokenize(a.description)) - GENERIC_TERMS - set(tokenize(a.name))) for a in agents
    ]
    print(
        "content words in the description (Q02 counts these): "
        + str(sorted(Counter(words).items()))
    )
    same_name = sum(p.first_name == p.second_name for p in report.pairs)
    print(f"Q06 pairs between copies of one name: {same_name}")
    scores: list[float] = []
    for i, first in enumerate(agents):
        for second in agents[i + 1 :]:
            if first.platform == second.platform and first.name != second.name:
                scores.append(
                    jaccard(set(tokenize(first.description)), set(tokenize(second.description)))
                )
    print("description Jaccard over pairs of different names: " + _histogram(scores))
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1:]))
