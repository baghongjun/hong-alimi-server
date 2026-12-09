"""내 컴퓨터에서 한 번 실행해 보는 스크립트.

    pip install requests
    python run_local.py

키가 있으면:  (Windows PowerShell)  $env:DATA_GO_KR_KEY="발급받은 Decoding 키"
             (Mac/Linux)            export DATA_GO_KR_KEY="발급받은 Decoding 키"
"""
import json

from collector.snapshot import build_snapshot

if __name__ == "__main__":
    snap = build_snapshot("songgong")
    print(json.dumps(snap, ensure_ascii=False, indent=2))
