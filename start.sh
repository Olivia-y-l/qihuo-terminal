#!/usr/bin/env bash
cd "$(dirname "$0")"
python run.py &
sleep 2
python -c "import webbrowser; webbrowser.open('http://127.0.0.1:8010')"
wait
