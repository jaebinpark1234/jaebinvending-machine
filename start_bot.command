#!/bin/zsh
# 이 파일을 더블클릭하면 텔레그램 봇이 실행됩니다.
cd -- "$(dirname "$0")"
exec /usr/bin/python3 -u app.py
