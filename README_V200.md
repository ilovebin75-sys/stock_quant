# QQQM V200: local Kiwoom CLI API schema index

Read-only package file inspection. No network calls, no trading commands, no credentials read, no state database writes.

```bash
cd ~/stock_quant
unzip -o ~/Downloads/qqqm_live_v200.zip -d .
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B inspect_kiwoom_specs_v200.py
```

The script reports locations of local source lines referencing six relevant API IDs; it does NOT authenticate the live API response, broker LOC cutoff, or execution IDs. Share output to plan targeted schema extraction. Do not use `--confirm`.
