"""전환 쌍 끄기 (tqqq / soxl / spxl 쌍). 백업 후 적용하고, 파일을 다시 읽어 실제로 꺼졌는지 확인한다."""
import json, shutil
from pathlib import Path
p = Path.home() / "stock_quant" / "qt_config.json"
shutil.copy(p, str(p) + ".bak_20261121_pairs_off2")
c = json.loads(p.read_text()); S = c["strategies"]
for sid in ("tqqq_pro", "sqqq_pro", "soxl_pro", "soxs_pro", "spxl_pro", "spxs_pro"):
    S[sid]["enabled"] = False
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
chk = json.loads(p.read_text())["strategies"]                      # 디스크에서 다시 읽어 검증
assert all(chk[s]["enabled"] is False for s in ("tqqq_pro", "sqqq_pro", "soxl_pro", "soxs_pro", "spxl_pro", "spxs_pro")), "저장 실패"
print("저장 확인 완료. 켜진 전략:", {k: (v.get("enabled"), v.get("sell_enabled")) for k, v in chk.items() if v.get("enabled")})
