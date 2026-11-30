"""soxl_pro / soxs_pro 설정 추가 (꺼짐, 매도 꺼짐). 사용: python3 qt/add_soxl_pro_config.py <SOXL거래소> <SOXS거래소>"""
import json, shutil, sys
from pathlib import Path
import sys
if len(sys.argv) != 3: sys.exit("사용: add_soxl_pro_config.py <SOXL거래소> <SOXS거래소>  (NASDAQ|NYSE|AMEX)")
exl, exs = sys.argv[1].upper(), sys.argv[2].upper()
assert exl in ("NASDAQ", "NYSE", "AMEX") and exs in ("NASDAQ", "NYSE", "AMEX")
cfgp = Path.home() / "stock_quant" / "qt_config.json"
tpl = json.loads((Path(__file__).parent / "tests" / "template_config.json").read_text())["strategies"]
shutil.copy(cfgp, str(cfgp) + ".bak_20261121_soxpro")
c = json.loads(cfgp.read_text()); S = c["strategies"]
for sid, ex in (("soxl_pro", exl), ("soxs_pro", exs)):
    if sid in S: print(sid, "이미 있음"); continue
    b = json.loads(json.dumps(tpl[sid])); b.update(enabled=False, sell_enabled=False, exchange=ex, history_start="20261123")
    b["params"]["signal_exchange"] = exl
    S[sid] = b
cfgp.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
print({k: (v.get("enabled"), v.get("sell_enabled")) for k, v in S.items() if k.startswith("sox")})
