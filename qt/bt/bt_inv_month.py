import sys, io, contextlib, json; sys.path.insert(0,'bt')
with contextlib.redirect_stdout(io.StringIO()):
    from bt_all import PAIRS, bud, P2
out={}
for L,S,sp,tp in PAIRS:
    r=P2(L,S,sp).run("20250101","20261231",tp=tp,qty=bud)
    m={}
    for d,(p,i) in r["series"].items(): m[d[:6]]=max(m.get(d[:6],0),i)
    out[f"{L}/{S}"]=m
months=sorted(set(k for m in out.values() for k in m))
res={"months":months,"series":{k:[round(m.get(x,0)) for x in months] for k,m in out.items()}}
tot=[]
print(json.dumps(res,ensure_ascii=False))
