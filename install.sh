#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$SCRIPT_DIR/ACCESS/.venv"
BIN_DIR="${HOME}/.local/bin"

echo "Installing ACCESS..."

# 1. Ensure Python 3 is available
if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is required but not installed." >&2
    exit 1
fi

# 2. Create virtual environment if missing
if [ ! -x "$VENV_DIR/bin/python" ]; then
    echo "Creating virtual environment in $VENV_DIR..."
    python3 -m venv "$VENV_DIR"
fi

# 3. Install dependencies
echo "Installing dependencies..."
"$VENV_DIR/bin/python" -m pip install --upgrade pip >/dev/null
"$VENV_DIR/bin/pip" install -r "$SCRIPT_DIR/ACCESS/requirements.txt"

# 4. Install global `access` command
chmod +x "$SCRIPT_DIR/run.sh"
mkdir -p "$BIN_DIR"
ln -sf "$SCRIPT_DIR/run.sh" "$BIN_DIR/access"

echo ""
echo "Installed command: $BIN_DIR/access -> $SCRIPT_DIR/run.sh"

# 5. Ensure ~/.local/bin is in PATH for zsh/bash if not already present
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
    EXPORT_LINE='export PATH="$HOME/.local/bin:$PATH"'
    for rc in "$HOME/.zshrc" "$HOME/.bashrc"; do
        if [ -f "$rc" ] && ! grep -q '\.local/bin' "$rc"; then
            printf '\n# Added by ACCESS installer\n%s\n' "$EXPORT_LINE" >> "$rc"
            echo "Added $BIN_DIR to $rc"
        fi
    done
    echo "Restart your terminal or run: export PATH=\"\$HOME/.local/bin:\$PATH\""
fi

echo ""
echo "Done! Type 'access' in your terminal from anywhere to start ACCESS."
