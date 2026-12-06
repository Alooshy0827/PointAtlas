#!/bin/zsh
cd -- "${0:A:h}" || exit 1
url='http://127.0.0.1:18765/'

page_ready() {
    curl -fsS --noproxy '*' --max-time 2 "$url" 2>/dev/null | grep -q '指间万象'
}
if page_ready; then
    open "$url"
    exit $?
fi
if [[ ! -x .venv/bin/python ]]; then
    print '请先按 README.md 安装网页依赖。'
    exit 1
fi
print '正在加载网页和看图模型，就绪后将自动打开浏览器。'
print "本机地址为 $url"
print '体验期间请保留此窗口。按 Control-C 即可停止服务。'
launcher_pid=$$
(
    for attempt in {1..90}; do
        sleep 1
        kill -0 "$launcher_pid" 2>/dev/null || exit 0
        if page_ready; then
            open "$url"
            exit
        fi
    done
) &
exec .venv/bin/python run_explore.py
