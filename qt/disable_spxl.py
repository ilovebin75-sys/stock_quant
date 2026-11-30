"""기존 spxl 전략 끄기 (백업 후)."""
import json, shutil
from pathlib import Path
p = Path.home() / "stock_quant" / "qt_config.json"
shutil.copy(p, str(p) + ".bak_20261121_spxl_off")
c = json.loads(p.read_text())
c["strategies"]["spxl"]["enabled"] = False
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
print({k: (v.get("enabled"), v.get("sell_enabled")) for k, v in c["strategies"].items() if v.get("enabled")})
print("spxl:", c["strategies"]["spxl"]["enabled"])
