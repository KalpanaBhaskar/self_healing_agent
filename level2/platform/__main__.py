"""Offline contract check. No Groq, Docker, or network access."""
from pathlib import Path
import json
import sys
from . import context, validate, assemble

if sys.argv[1:]:
    for path in sys.argv[1:]:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if "ctx" in data:
            validate(data["ctx"],data["impact"],data["advice"],data)
        elif "report" in data:
            validate(data)
        else:
            context(data)
        print("PASS",Path(path).name)
else:
    paths=sorted(Path(__file__).with_name("examples").glob("*.json"))
    if not paths:
        raise SystemExit("No examples found")
    for path in paths:
        sample = json.loads(path.read_text(encoding="utf8"))
        result = assemble(sample["ctx"], lambda ctx: sample["impact"],
                          lambda ctx,impact: sample["advice"],lambda ctx,impact,advice: sample)
        print("PASS",path.name,result["approval_status"],"applied =",result["applied"])
