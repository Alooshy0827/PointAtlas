#!/bin/sh
cd "$(dirname "$0")" || exit 1
if [ -x .venv/bin/python ]; then
    py=.venv/bin/python
else
    py=python3
fi
"$py" -B tools/launch_experience.py || {
    echo "请使用 Python 3.12+ 安装 requirements-explore.txt，或打开 frontend/home/demo/pointatlas.mp4。"
    if command -v open >/dev/null; then open frontend/home/demo/pointatlas.mp4; fi
    exit 1
}
