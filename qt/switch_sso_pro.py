"""sso 끄기 + sso_pro 켜기(보유 SSO 입고 등록). sds_pro 는 설정만 추가하고 꺼둔다. 사용: python3 qt/switch_sso_pro.py <SSO보유수량> [SDS거래소=NYSE]"""
import json, shutil, sys
from pathlib import Path
if len(sys.argv) < 2: sys.exit("사용: switch_sso_pro.py <SSO보유수량> [SDS거래소]")
n = int(sys.argv[1]); exs = (sys.argv[2] if len(sys.argv) > 2 else "NYSE").upper()
assert n >= 0 and exs in ("NASDAQ", "NYSE", "AMEX")
cfgp = Path.home() / "stock_quant" / "qt_config.json"
tpl = json.loads((Path(__file__).parent / "tests" / "template_config.json").read_text())["strategies"]
shutil.copy(cfgp, str(cfgp) + ".bak_20261121_ssopro_on")
c = json.loads(cfgp.read_text()); S = c["strategies"]
for sid, ex in (("sso_pro", "NYSE"), ("sds_pro", exs)):
    if sid not in S:
        b = json.loads(json.dumps(tpl[sid])); b.update(enabled=False, sell_enabled=False, exchange=ex, history_start="20261123")
        b["params"]["signal_exchange"] = "NYSE"
        S[sid] = b
S["sso"]["enabled"] = False
S["sso_pro"].update(enabled=True, sell_enabled=True, auto_rebase_manual_sell=True)
if n:
    S["sso_pro"]["transfer_in"] = [{"id": "sso_pro_initial_20261121", "shares": n}]
S["sds_pro"].update(enabled=False, sell_enabled=False)
seen = {}
for k, v in S.items():
    if v.get("enabled"):
        assert v["symbol"] not in seen, ("중복 종목", v["symbol"], k, seen[v["symbol"]]); seen[v["symbol"]] = k
cfgp.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
print({k: (v.get("enabled"), v.get("sell_enabled")) for k, v in S.items() if k in ("sso", "sso_pro", "sds_pro")})
print("sso_pro transfer_in:", S["sso_pro"].get("transfer_in"), "| tp", S["sso_pro"]["params"]["tp_multiplier"], "a_qty", S["sso_pro"]["params"]["a_qty"])
