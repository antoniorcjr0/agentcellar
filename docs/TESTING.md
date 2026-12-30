# Testing AgentCellar in 10 minutes

## Who this is for
People who use Claude Code, Codex or both, and have some agents (subagents) already. You do not need to know how AgentCellar works. We want to know where it confuses you.

## Prerequisites
- Python 3.11 or newer, and [`uv`](https://docs.astral.sh/uv/).
- Claude Code and/or Codex, with a few agents in your projects or your user folders.
- Linux or macOS. Windows is not supported yet.

## Install
One line (AgentCellar is not on PyPI yet, so it comes from GitHub):

```bash
uv tool install git+https://github.com/antoniorcjr0/agentcellar
```

Check it worked:

```bash
agentcellar --version
```

## First run
Type the program name and follow the questions. It only reads your files until you say yes.

```bash
agentcellar
```

It looks for your project folders, asks once, registers the agent folders you accept and prints a short how-to card. It also says where its own data lives (by default `~/.agentcellar`).

## Five things to try
Use the names of your own agents (the how-to card shows some).

1. See your agents and what they do:

   ```bash
   agentcellar list
   ```

2. Look at one agent in detail:

   ```bash
   agentcellar show NAME
   ```

3. Ask which agent fits a task (matching is on English words):

   ```bash
   agentcellar find "review a pull request"
   ```

4. See the plan to copy an agent to the other tool. It prints the plan and asks before it writes anything, so you can answer no:

   ```bash
   agentcellar replicate NAME
   ```

5. Open the read-only page in your browser:

   ```bash
   agentcellar ui
   ```

## What it never does without your yes
- It never edits the folders where your agents live, except when you confirm the plan of `replicate` or `promote`, which write a new file and show it first.
- It never registers itself with Claude Code or Codex unless you answer yes to that question (the default is no, and it prints the exact command and its undo first).
- It never overwrites or deletes a file it did not create.
- It makes no network call, runs no language model and needs no API key.

## Remove it completely
```bash
uv tool uninstall agentcellar
rm -rf ~/.agentcellar
```

`~/.agentcellar` is only AgentCellar's own folder (the list of registered folders and its copies). If you set `AGENTCELLAR_HOME`, remove that folder instead. Your agents are not in it. `agentcellar sources` only lists paths; removing a source never deletes your agent files. If you said yes to the Claude Code or Codex question, the start output printed the undo command for it.

## What to tell us
Please answer these three questions, in the [feedback form](https://github.com/antoniorcjr0/agentcellar/issues/new?template=tester-feedback.yml) or in your own words:

1. Where did you hesitate?
2. What did you expect and not find?
3. Did a number or a message look wrong?

Remove personal paths and never paste agent contents that hold secrets.
