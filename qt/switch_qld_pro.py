"""qld_pro / qid_pro 설정 추가(없을 때) + qld 끄기 + qld_pro 켜기(보유 QLD 1주 입고 등록). qid_pro 는 꺼둔 채. 백업 후 적용."""
import json, shutil
from pathlib import Path
cfgp = Path.home() / "stock_quant" / "qt_config.json"
tpl = json.loads((Path(__file__).parent / "tests" / "template_config.json").read_text())["strategies"]
shutil.copy(cfgp, str(cfgp) + ".bak_20261121_qldpro_on")
c = json.loads(cfgp.read_text())
S = c["strategies"]
for sid in ("qld_pro", "qid_pro"):
    if sid not in S:
        b = dict(tpl[sid]); b.update(enabled=False, sell_enabled=False, history_start="20261123")
        if sid == "qid_pro": b["exchange"] = "NYSE"
        S[sid] = b
S["qld"]["enabled"] = False
S["qld_pro"].update(enabled=True, sell_enabled=True, auto_rebase_manual_sell=True,
                    transfer_in=[{"id": "qld_pro_initial_20261121", "shares": 1}])
S["qid_pro"].update(enabled=False, sell_enabled=False)
seen = {}
for k, v in S.items():
    if v.get("enabled"):
        assert v["symbol"] not in seen, ("중복 종목", v["symbol"], k, seen[v["symbol"]]); seen[v["symbol"]] = k
cfgp.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
print({k: (v.get("enabled"), v.get("sell_enabled")) for k, v in S.items()})
print("qld_pro exch", S["qld_pro"]["exchange"], "tp", S["qld_pro"]["params"]["tp_multiplier"], "| qid_pro exch", S["qid_pro"]["exchange"])
