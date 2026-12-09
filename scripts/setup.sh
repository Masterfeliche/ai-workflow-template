#!/usr/bin/env bash
set -euo pipefail

echo "=== AI Workflow v5 Setup ==="
echo ""

# Check for git
if ! git rev-parse --is-inside-work-tree &>/dev/null; then
    echo "Error: Run this from inside a git repository."
    exit 1
fi

ROOT=$(git rev-parse --show-toplevel)

# Install commit-msg hook
if [ -f "$ROOT/scripts/install-hooks.py" ]; then
    python3 "$ROOT/scripts/install-hooks.py"
    echo "Commit-msg hook installed."
else
    echo "Warning: scripts/install-hooks.py not found, skipping hook install."
fi

# Create placeholder docs
for dir in docs/architecture docs/design docs/kb docs/features/template; do
    mkdir -p "$ROOT/$dir"
done

# Ensure state directory exists
mkdir -p "$ROOT/.ai-workflow/state/features"

# Add state files to gitignore
if [ -f "$ROOT/.gitignore" ]; then
    grep -q ".ai-workflow-state.json" "$ROOT/.gitignore" 2>/dev/null || echo ".ai-workflow-state.json" >> "$ROOT/.gitignore"
    grep -q ".ai-workflow/" "$ROOT/.gitignore" 2>/dev/null || echo ".ai-workflow/" >> "$ROOT/.gitignore"
else
    printf ".ai-workflow-state.json\n.ai-workflow/\n" > "$ROOT/.gitignore"
fi

echo ""
echo "Setup complete. Usage:"
echo "  python scripts/ai-feature.py start TICKET-001 --tier normal"
echo "  python scripts/ai-feature.py status"
echo "  python scripts/ai-feature.py approve plan"
echo ""
echo "See AGENTS.md for the full lifecycle."
