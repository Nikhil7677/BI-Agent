#!/bin/bash
set -e

# Install python@3.11 if not installed
if ! brew ls --versions python@3.11 > /dev/null; then
  echo "Installing Python 3.11..."
  brew install python@3.11
fi

# Install NVM if not installed
if [ ! -d "$HOME/.nvm" ]; then
  echo "Installing NVM..."
  curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.1/install.sh | bash
fi

# Load NVM
export NVM_DIR="$HOME/.nvm"
[ -s "$NVM_DIR/nvm.sh" ] && \. "$NVM_DIR/nvm.sh"

# Install Node 20 and monday mcp
echo "Installing Node 20..."
nvm install 20
nvm use 20

echo "Installing monday-api-mcp..."
npm install -g @mondaydotcomorg/monday-api-mcp@latest

# Create Python virtual environment and install dependencies
echo "Setting up Python venv..."
$(brew --prefix)/opt/python@3.11/bin/python3 -m venv venv
source venv/bin/activate

echo "Installing Python requirements..."
pip install -r requirements.txt

echo "Setup Complete!"
