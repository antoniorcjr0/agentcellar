"""Opt-in smoke measurement: does Claude Code call find_agent from the server instructions alone?

Runs `claude -p` once per prompt in scripts/claude_use/prompts.json against `agentcellar serve`,
with a temporary AgentCellar home and the fixture agents. It costs real money (it stops when the
total passes --total-budget) and is a smoke measurement, not a benchmark.

    uv run python scripts/measure_claude_use.py [--model haiku] [--total-budget 1.5]

It never runs `claude mcp add` and never writes under ~/.claude itself. It passes the server
through a temporary --mcp-config file and turns session persistence off.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENTRY = str(Path(sys.executable).parent / "agentcellar")
TOOL = "mcp__agentcellar__find_agent"


def listing(folder: Path) -> list[str]:
    rows = []
    for path in sorted(folder.rglob("*")) if folder.exists() else []:
        if path.is_file():
            info = path.stat()
            rows.append(f"{path.relative_to(folder)}\t{info.st_size}\t{int(info.st_mtime)}")
    return rows


def run_prompt(
    prompt: str, config: Path, env: dict[str, str], model: str, cap: float, cwd: Path
):
    command = [
        "claude", "-p", prompt,
        "--model", model,
        "--max-budget-usd", str(cap),
        "--mcp-config", str(config),
        "--strict-mcp-config",
        "--allowedTools", "mcp__agentcellar",
        "--no-session-persistence",
        "--output-format", "stream-json",
        "--verbose",
    ]  # fmt: skip
    # An empty cwd keeps this repository's CLAUDE.md and project subagents out of the run, so
    # the measurement sees the server instructions alone.
    done = subprocess.run(
        command, env=env, cwd=cwd, capture_output=True, text=True, timeout=180
    )
    tools: list[str] = []
    cost = 0.0
    for line in done.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "assistant":
            for block in event["message"].get("content", []):
                if block.get("type") == "tool_use":
                    tools.append(block["name"])
        if event.get("type") == "result":
            cost = float(event.get("total_cost_usd") or 0.0)
    return tools, cost, done.returncode


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="haiku")
    parser.add_argument("--total-budget", type=float, default=1.5)
    parser.add_argument("--per-prompt-budget", type=float, default=0.1)
    args = parser.parse_args()

    prompts = json.loads((HERE / "claude_use" / "prompts.json").read_text(encoding="utf-8"))
    claude_home = Path.home() / ".claude"
    before = listing(claude_home)
    print(
        "claude --version:",
        subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip(),
    )
    print("model:", args.model)

    counts = {"tp": 0, "fn": 0, "fp": 0, "tn": 0}
    spent = 0.0
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        env = {**os.environ, "AGENTCELLAR_HOME": str(home)}
        subprocess.run(
            [ENTRY, "sources", "add", str(HERE / "claude_use" / "agents")],
            env=env,
            check=True,
            capture_output=True,
        )
        config = Path(tmp) / "mcp.json"
        config.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "agentcellar": {
                            "command": ENTRY,
                            "args": ["serve"],
                            "env": {"AGENTCELLAR_HOME": str(home)},
                        }
                    }
                }
            )
        )
        workdir = Path(tmp) / "work"
        workdir.mkdir()
        print("expected\tobserved\tother_agentcellar_tools\tcost\tprompt")
        for item in prompts:
            if spent >= args.total_budget:
                print("STOPPED: total budget reached; remaining prompts not run")
                break
            tools, cost, code = run_prompt(
                item["prompt"], config, env, args.model, args.per_prompt_budget, workdir
            )
            spent += cost
            called = TOOL in tools
            other = sorted({t for t in tools if t.startswith("mcp__agentcellar__") and t != TOOL})
            key = ("tp" if called else "fn") if item["should_call"] else ("fp" if called else "tn")
            counts[key] += 1
            shown = item["prompt"].encode("ascii", "backslashreplace").decode()
            extra = ",".join(other) or "-"
            row = f"{item['should_call']}\t{called}\t{extra}\t{cost:.4f}\t{shown}  (exit {code})"
            print(row)
    print("counts:", counts, f"total cost USD {spent:.4f}")
    after = listing(claude_home)
    print("~/.claude listing identical before and after:", before == after)
    for label, rows in (
        ("only before", set(before) - set(after)),
        ("only after", set(after) - set(before)),
    ):
        for row in sorted(rows):
            print(f"  {label}: {row}")
    print("smoke measurement, not a benchmark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
