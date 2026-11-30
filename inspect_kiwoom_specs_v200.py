#!/usr/bin/env python3
"""Read-only inspection of installed kiwoomcli schema text. Never loads credentials or sends orders."""
import argparse, importlib.util, json, pathlib, re, sys
API_IDS = ('ust20000','ust20001','ust20003','ust21150','ust21510','ust31490')
KEYWORDS = ('ord_no','orig_ord_no','cntr_no','cntr_qty','cntr_uv','return_code','return_msg','trde_tp','loc')
MAX_BYTES=2_000_000

def inspect(root):
    out=[]
    for path in root.rglob('*'):
        if not path.is_file() or path.suffix.lower() not in ('.py','.json','.yaml','.yml','.toml','.md'):
            continue
        try:
            if path.stat().st_size > MAX_BYTES: continue
            data=path.read_text(encoding='utf-8',errors='replace')
        except OSError: continue
        lines=data.splitlines()
        for i,line in enumerate(lines):
            if any(re.search(r'(?<![a-zA-Z0-9])'+a+r'(?![a-zA-Z0-9])',line,re.I) for a in API_IDS):
                # Print only non-sensitive API ID and file location, never source contents
                out.append({'file':str(path.relative_to(root)),'line':i+1,'api_ids':[a for a in API_IDS if a.lower() in line.lower()]})
                if len(out)>=150: return out
    return out

def main():
    p=argparse.ArgumentParser();p.add_argument('--package',default='kiwoomcli');p.add_argument('--root');a=p.parse_args()
    if a.root: root=pathlib.Path(a.root).expanduser().resolve()
    else:
        spec=importlib.util.find_spec(a.package)
        if spec is None: print(json.dumps({'status':'PACKAGE_NOT_FOUND','package':a.package}));return 2
        root=pathlib.Path(next(iter(spec.submodule_search_locations)) if spec.submodule_search_locations else spec.origin).resolve()
        if root.is_file():root=root.parent
    if not root.is_dir():print(json.dumps({'status':'INVALID_ROOT'}));return 2
    hits=inspect(root)
    print(json.dumps({'status':'V200_LOCAL_SPEC_INDEX_COMPLETED','package_root':str(root),'matches':hits,'authenticated_ack':False,'authenticated_loc_cutoff':False,'broker_orders_sent':0,'live_orders_enabled':False,'safe_to_enable_live_orders':False},ensure_ascii=False,indent=2))
    return 0
if __name__=='__main__':sys.exit(main())
