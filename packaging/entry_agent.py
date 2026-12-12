"""PyInstaller entry script for pcmole-agent.exe (per-session agent, windowed)."""
import sys

from pcmole.agent.main import main

if __name__ == "__main__":
    sys.exit(main())
