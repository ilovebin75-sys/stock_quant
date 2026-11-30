"""실제 설정의 tqqq_pro / sqqq_pro EMA 를 10/20 으로 변경 (백업 후)."""
import json, shutil
from pathlib import Path
p = Path.home() / "stock_quant" / "qt_config.json"
shutil.copy(p, str(p) + ".bak_20261120_ema")
c = json.loads(p.read_text())
for sid in ("tqqq_pro", "sqqq_pro"):
    c["strategies"][sid]["params"].update(ema_fast=10, ema_slow=20)
    print(sid, c["strategies"][sid]["params"]["ema_fast"], c["strategies"][sid]["params"]["ema_slow"],
          "enabled=", c["strategies"][sid]["enabled"])
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
