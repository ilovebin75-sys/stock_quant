#!/usr/bin/env python3
"""STEP33: Kiwoom READ-ONLY safety audit. NEVER submits orders or approves execution."""
import argparse, json, os, shutil, subprocess
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation, ROUND_UP
from pathlib import Path

ROOT=Path("step23_kiwoom_results")
SOURCE=ROOT/"step32_integer_optimized_redacted.json"
LEDGER=ROOT/"strategy_001_ledger.json"
OUTPUT=ROOT/"step33_safety_audit_redacted.json"
SYMBOLS=("TSLA","NVDA","QQQ")
BUDGET=Decimal("3000")
CAP=Decimal("0.45")
CENT=Decimal("0.01")

def D(v):
    n=Decimal(str(v))
    if not n.is_finite(): raise ValueError("nonfinite number")
    return n

def save(status, checks, blockers, estimates=None):
    ROOT.mkdir(exist_ok=True)
    payload={"step":33,"status":status,"checked_utc":datetime.now(timezone.utc).isoformat(),
             "profile_alias":"quant_bin","budget_usd":"3000.00",
             "execution_approved":False,"real_orders_enabled":False,
             "checks":checks,"blockers":blockers,"estimates":estimates or {}}
    tmp=OUTPUT.with_suffix(".tmp")
    with open(tmp,"w",encoding="utf-8") as f: json.dump(payload,f,ensure_ascii=False,indent=2)
    os.chmod(tmp,0o600); os.replace(tmp,OUTPUT)
    print("STEP33:",status)
    for k,v in checks.items(): print(f"{k}: {v}")
    print("UNVERIFIED / BLOCKERS:")
    for b in blockers: print(" -",b)
    print("Status:",OUTPUT)
    print("Execution NOT approved; NO orders sent.")

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def cli_read(command, profile, timeout):
    exe=shutil.which("kiwoomcli")
    if not exe: return "UNAVAILABLE (kiwoomcli not on PATH)"
    argv=[exe,"overseas","accounts",command,"--profile",profile,"--format","json"]
    try:
        proc=subprocess.run(argv,capture_output=True,text=True,timeout=timeout,check=False)
    except (OSError,subprocess.TimeoutExpired):
        return "UNVERIFIED (CLI failure or timeout)"
    if proc.returncode!=0: return "UNVERIFIED (CLI nonzero exit)"
    try:
        obj=json.loads(proc.stdout)
    except json.JSONDecodeError:
        return "UNVERIFIED (CLI output not JSON)"
    if not isinstance(obj,dict): return "UNVERIFIED (unexpected response shape)"
    # Only a successful, explicit empty list for today's fills is recognized.
    if command=="order-fills-today":
        if obj.get("return_code")==0 and obj.get("result_list")==[]:
            return "EMPTY_TODAY_ONLY (not historical reconciliation)"
        return "UNVERIFIED (fills present or response ambiguous)"
    # Balance/cash/open-order formats differ by endpoint and CLI release.
    # We deliberately do not infer account cash or no-open-orders from a generic code.
    if command=="open-orders":
        return "UNVERIFIED (requires endpoint-specific parsing)"
    if command=="cash":
        return "UNVERIFIED (USD available-to-trade field not mapped)"
    if command=="balance":
        return "UNVERIFIED (ticker holdings not independently parsed)"
    return "UNVERIFIED"

def main(args):
    checks={}
    blockers=[]
    estimates={}
    try:
        src=read_json(SOURCE)
        ledger=read_json(LEDGER)
        t=datetime.fromisoformat(src["checked_utc"])
        age=datetime.now(timezone.utc)-t
        if t.tzinfo is None or not timedelta(0)<=age<=timedelta(hours=args.max_age_hours):
            raise ValueError("STEP32 snapshot expired")
        if (src.get("step")!=32 or src.get("status")!="REVIEW_ONLY" or
            src.get("execution_approved") is not False or
            src.get("real_orders_enabled") is not False or
            D(src.get("budget_usd"))!=BUDGET or src.get("symbols")!=list(SYMBOLS)):
            raise ValueError("STEP32 status/config invalid")
        if (ledger.get("schema_version")!=1 or
            ledger.get("strategy_id")!="kiwoom_us_quant_001" or
            ledger.get("profile_alias")!="quant_bin" or
            ledger.get("symbols")!=list(SYMBOLS) or
            D(ledger.get("budget_usd"))!=BUDGET or
            ledger.get("real_order_enabled") is not False or
            ledger.get("broker_reconciliation")!="NOT_VERIFIED" or
            ledger.get("confirmed_fills")!=[] or ledger.get("pending_orders")!=[]):
            raise ValueError("local strategy ledger changed or not reconciled")
        rows=src["rows"]
        if len(rows)!=3 or {r["ticker"] for r in rows}!=set(SYMBOLS):
            raise ValueError("ticker rows invalid")
        fee_rate=D(src["details"]["fee_rate_assumption"])
        if not Decimal("0")<=fee_rate<=Decimal(".05"):
            raise ValueError("fee assumption invalid")
        gross_total=Decimal(0); fee_total=Decimal(0)
        for r in rows:
            price=D(r["indicative_ask_usd"])
            shares=r["paper_shares"]
            if type(shares) is not int or shares<1 or price<=0:
                raise ValueError("invalid shares/price")
            gross=price*shares
            fee=(gross*fee_rate).quantize(CENT,rounding=ROUND_UP)
            if abs(gross-D(r["gross_usd"]))>Decimal(".001") or fee!=D(r["fee_usd"]):
                raise ValueError("STEP32 gross/fee mismatch")
            gross_total+=gross; fee_total+=fee
        total=gross_total+fee_total
        if total>BUDGET or abs(total-D(src["details"]["estimated_total_usd"]))>Decimal(".001"):
            raise ValueError("budget or total mismatch")
        if any(D(r["gross_usd"])>CAP*gross_total for r in rows):
            raise ValueError("actual invested weight cap breached")
        estimates={"gross_usd":str(gross_total),"fees_assumed_usd":str(fee_total),
                   "total_usd":str(total),"remaining_usd":str(BUDGET-total)}
        checks["STEP32_snapshot"]="PASS (within age limit)"
        checks["ledger_local_zero_start"]="PASS (NOT broker reconciled)"
        checks["integer_shares_budget_45pct"]="PASS (indicative only)"
    except (OSError,ValueError,KeyError,TypeError,InvalidOperation,json.JSONDecodeError) as e:
        checks["local_validation"]="FAIL"
        blockers.append("Local data invalid: "+str(e)[:140])
        return save("BLOCKED",checks,blockers)
    blockers.extend([
        "US exchange holiday and early-close calendar NOT verified",
        "Intraday quote timestamp, spread and liquidity NOT verified",
        "Broker historical fills and cumulative strategy spend NOT reconciled",
        "Actual broker fee schedule / FX costs NOT verified",
        "This script NEVER authorizes live execution",
    ])
    if args.confirm_real_read:
        for command in ("balance","cash","open-orders","order-fills-today"):
            result=cli_read(command,args.profile,args.timeout)
            checks["broker_"+command]=result
            if result.startswith("UNVERIFIED") or result.startswith("UNAVAILABLE"):
                blockers.append(command+": account response not independently verified")
        blockers.append("Broker reads are diagnostic only; no order permission")
    else:
        checks["broker_reads"]="SKIPPED (use --confirm-real-read)"
        blockers.append("Broker cash, positions, open orders and today's fills NOT checked")
    return save("REVIEW_ONLY",checks,blockers,estimates)

if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action",choices=["check"])
    ap.add_argument("--profile",default="quant_bin",choices=["quant_bin"])
    ap.add_argument("--confirm-real-read",action="store_true")
    ap.add_argument("--timeout",type=int,default=30)
    ap.add_argument("--max-age-hours",type=int,default=24)
    args=ap.parse_args()
    if not 5<=args.timeout<=120 or not 1<=args.max_age_hours<=24:
        ap.error("timeout 5..120 and max-age-hours 1..24 required")
    main(args)
