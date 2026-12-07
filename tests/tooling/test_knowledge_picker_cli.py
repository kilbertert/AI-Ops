"""独立选库验收入口的帮助无需启动 Docker 或浏览器。"""

import subprocess
import sys
from pathlib import Path


def test_picker_cli_help():
    script = Path(__file__).resolve().parents[2] / "tools/verification/verify_consumer_knowledge_picker.py"
    result = subprocess.run(
        [sys.executable, str(script), "--help"], capture_output=True, text=True, check=True
    )
    for flag in ("--out", "--knowledge-plugin", "--plugin-public-key", "--prompt-browser"):
        assert flag in result.stdout
