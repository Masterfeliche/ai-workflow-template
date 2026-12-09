# AI Engineering Workflow v5

A token-lean, structured workflow for AI-assisted software development with Claude Code.

## What It Does

Gives your AI coding sessions a repeatable lifecycle with evidence gates, so work is tracked, reviewed, and committed in a consistent way across any project.

**Normal tier:** `IDLE → ANALYSIS → PLAN → EXECUTE → VERIFY → FINAL`
Human gates at **plan** and **verify** — everything else auto-advances.

**High-risk tier:** `IDLE → ANALYSIS → DESIGN → PLAN → EXECUTE → VERIFY → LEARN → FINAL`
For money, auth, migrations, and external integrations.

## Quick Start

### Option A: Use as GitHub Template

1. Click **Use this template** on GitHub
2. Clone your new repo
3. Run setup:

```bash
bash scripts/setup.sh
```

### Option B: Add to Existing Project

Copy these files into your project:

```
AGENTS.md                        # Workflow instructions (42 lines)
CLAUDE.md                        # Model policy and conventions
.ai-workflow.yaml                # Configuration
scripts/ai-feature.py            # State machine and gates
docs/features/template/LEAN.md   # Normal-tier SSOT template
docs/features/template/README.md # High-risk SSOT template
tests/test_workflow.py            # Workflow tests
```

Then run `bash scripts/setup.sh`.

## Usage

```bash
# Start a ticket
python scripts/ai-feature.py start TICKET-001 --tier normal

# Check status
python scripts/ai-feature.py status

# Approve gates
python scripts/ai-feature.py approve plan
python scripts/ai-feature.py approve verify

# Advance through non-gated phases
python scripts/ai-feature.py advance

# Work on subtasks
python scripts/ai-feature.py next-subtask SUB-1.1
python scripts/ai-feature.py complete-subtask SUB-1.1

# Finish
python scripts/ai-feature.py finalize
```

## Token Efficiency

V5 is designed to minimize token consumption:

| File | Size | Tokens |
|------|------|--------|
| AGENTS.md | 42 lines | ~418 |
| LEAN template | 35 lines | ~154 |
| **Per-conversation overhead** | | **~573** |

AGENTS.md is loaded every turn, so keeping it small saves tokens across the entire conversation.

## Model Policy (in CLAUDE.md)

| Task | Model | Why |
|------|-------|-----|
| Most work | Sonnet | Best cost/quality ratio |
| High-risk tickets | Opus | Complex reasoning needed |
| Read-only subagents | Haiku | Cheapest for search/test |

## Customization

Edit `.ai-workflow.yaml` to:

- Change required analysis sections (`lean_required_sections`)
- Toggle mutation checks per tier
- Adjust commit rules
- Point templates to different paths

## Requirements

- Python 3.8+
- Git
- No external Python dependencies (stdlib only)

## License

MIT
