"""qt_config.json 에 qld_pro / qid_pro (꺼짐, 매도 꺼짐) 추가. 사용: python3 qt/add_qld_pro_config.py <QID거래소 NASDAQ|NYSE|AMEX>"""
import json, shutil, sys
from pathlib import Path
ex = sys.argv[1].upper() if len(sys.argv) > 1 else sys.exit("QID 거래소를 인자로 주세요 (예: AMEX)")
assert ex in ("NASDAQ", "NYSE", "AMEX")
cfgp = Path.home() / "stock_quant" / "qt_config.json"
tpl = json.loads((Path(__file__).parent / "tests" / "template_config.json").read_text())["strategies"]
shutil.copy(cfgp, str(cfgp) + ".bak_20261121_qldpro")
cfg = json.loads(cfgp.read_text())
for sid in ("qld_pro", "qid_pro"):
    if sid in cfg["strategies"]:
        print(sid, "이미 있음 - 건너뜀"); continue
    b = dict(tpl[sid]); b.update(enabled=False, sell_enabled=False, history_start="20261123")
    if sid == "qid_pro": b["exchange"] = ex
    cfg["strategies"][sid] = b
cfgp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
print({k: (v.get("enabled"), v.get("sell_enabled")) for k, v in cfg["strategies"].items()})
