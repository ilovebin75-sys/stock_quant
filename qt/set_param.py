"""전략의 params 값 하나를 바꾼다(삭제는 값에 none). 사용: python3 qt/set_param.py 전략id 키 값    예) python3 qt/set_param.py ant max_buy_usd 150
k2계좌: 뒤에 --config ~/stock_quant/qt_config_k2.json (없으면 bin 설정 qt_config.json)
백업 후 저장, 다시 읽어 검증. 켜짐/꺼짐은 건드리지 않는다."""
import json, shutil, sys
from pathlib import Path
from datetime import datetime
argv = sys.argv[1:]
cfg_path = None
if "--config" in argv:                                    # [2026-12-06] k2 설정도 바꿀 수 있게
    i = argv.index("--config"); cfg_path = argv[i + 1]; argv = argv[:i] + argv[i + 2:]
if len(argv) != 3: sys.exit(__doc__)
sid, key, val = argv
p = Path(cfg_path).expanduser() if cfg_path else Path.home() / "stock_quant" / "qt_config.json"
print(f"설정 파일: {p}")
c = json.loads(p.read_text()); S = c["strategies"]
assert sid in S, ("설정에 없는 전략", sid)
print(f"{sid}.params.{key}: 현재 {S[sid].get('params', {}).get(key, '(없음)')!r} -> {val!r}")
bak = str(p) + ".bak_" + datetime.now().strftime("%Y%m%d_%H%M%S") + f"_param_{sid}_{key}"
shutil.copy(p, bak)
q = S[sid].setdefault("params", {})
if val.lower() == "none": q.pop(key, None)
else: q[key] = val
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"][sid]
assert (key not in n["params"]) if val.lower() == "none" else n["params"].get(key) == val, "저장 실패"
print(f"저장 확인 완료. {sid}.params.{key} = {n['params'].get(key, '(삭제됨)')} | 전략 {'켜짐' if n.get('enabled') else '꺼짐'} | 백업: {bak}")
