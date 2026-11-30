"""전략의 params 값 하나를 바꾼다(삭제는 값에 none). 사용: python3 qt/set_param.py 전략id 키 값    예) python3 qt/set_param.py ant max_buy_usd 150
백업 후 저장, 다시 읽어 검증. 켜짐/꺼짐은 건드리지 않는다."""
import json, shutil, sys
from pathlib import Path
if len(sys.argv) != 4: sys.exit(__doc__)
sid, key, val = sys.argv[1:]
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
assert sid in S, ("설정에 없는 전략", sid)
shutil.copy(p, str(p) + f".bak_20261128_param_{sid}")
q = S[sid].setdefault("params", {})
if val.lower() == "none": q.pop(key, None)
else: q[key] = val
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"][sid]
assert (key not in n["params"]) if val.lower() == "none" else n["params"].get(key) == val, "저장 실패"
print(f"저장 확인 완료. {sid}.params.{key} = {n['params'].get(key, '(삭제됨)')} | 전략 {'켜짐' if n.get('enabled') else '꺼짐'}")
