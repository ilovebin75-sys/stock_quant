"""전략의 사이클 1일차(cycle_start_date)를 지정한다. 사용 (~/stock_quant 에서): python3 qt/set_cycle_start.py 전략id YYYY-MM-DD   (삭제는 none)
이미 보유가 있어 2회차(A+B)부터 시작하려면 직전 미국 거래일을 1일차로 지정. 백업 후 저장, 다시 읽어 검증. 켜짐/꺼짐은 건드리지 않는다."""
import json, re, shutil, sys
from pathlib import Path
if len(sys.argv) != 3: sys.exit(__doc__)
sid, val = sys.argv[1:]
if val.lower() != "none" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", val): sys.exit("날짜는 YYYY-MM-DD")
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
assert sid in S, ("설정에 없는 전략", sid)
shutil.copy(p, str(p) + f".bak_20261129_cyclestart_{sid}")
if val.lower() == "none": S[sid].pop("cycle_start_date", None)
else: S[sid]["cycle_start_date"] = val
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"][sid]
assert n.get("cycle_start_date") == (None if val.lower() == "none" else val), "저장 실패"
print(f"저장 확인 완료. {sid}.cycle_start_date = {n.get('cycle_start_date', '(삭제됨)')} | 전략 {'켜짐' if n.get('enabled') else '꺼짐'}")
