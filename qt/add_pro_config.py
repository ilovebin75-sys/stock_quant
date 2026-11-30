"""qt_config.json 에 tqqq_pro / sqqq_pro (꺼짐, 매도 꺼짐) 를 추가한다. 실행 전 자동 백업."""
import json, shutil, sys
from pathlib import Path
cfgp = Path.home() / "stock_quant" / "qt_config.json"
tpl = json.loads((Path(__file__).parent / "tests" / "template_config.json").read_text())["strategies"]
shutil.copy(cfgp, str(cfgp) + ".bak_20261120_pro")
cfg = json.loads(cfgp.read_text())
for sid in ("tqqq_pro", "sqqq_pro"):
    if sid in cfg["strategies"]:
        print(sid, "이미 있음 - 건너뜀"); continue
    b = dict(tpl[sid]); b["enabled"] = False; b["sell_enabled"] = False; b["history_start"] = "20261123"
    cfg["strategies"][sid] = b
cfgp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
print({k: (v.get("enabled"), v.get("sell_enabled")) for k, v in cfg["strategies"].items()})
