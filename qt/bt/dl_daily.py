"""일봉 내려받기 (읽기 전용): cd ~/stock_quant && python3 qt/bt/dl_daily.py SOXL NYSE SOXS NYSE
-> qt/soxl_daily.json, qt/soxs_daily.json (원시 일봉, 5페이지)"""
import json, pathlib, shutil, subprocess, sys
exe = shutil.which("kiwoomcli") or sys.exit("kiwoomcli 를 찾을 수 없습니다")
a = sys.argv[1:]
for sym, ex in zip(a[0::2], a[1::2]):
    r = subprocess.run([exe, "overseas", "candles", "stock-daily", "--exchange", ex, "--code", sym,
                        "--adjusted", "raw", "--fx-applied", "no", "--pages", "10",
                        "--profile", "quant_bin", "--format", "json"], capture_output=True, text=True, timeout=120)
    try:
        p = json.loads(r.stdout); rows = p.get("result_list", [])
    except ValueError:
        msg = (r.stderr or r.stdout or "").strip().splitlines()
        print(sym, ex, "실패 -> 다른 거래소로 다시 받아 보세요:", msg[-1][:120] if msg else "응답 없음")
        continue
    pathlib.Path(f"qt/{sym.lower()}_daily.json").write_text(json.dumps(p))
    ds = sorted(x["dt"] for x in rows)
    print(sym, len(rows), "봉", ds[0] if ds else "-", "~", ds[-1] if ds else "-")
