"""Diagnóstico de solo lectura: muestra el estado y error de las publicaciones en Buffer."""
import json, os, urllib.request
from pathlib import Path
API = "https://api.buffer.com"
def gql(q, v=None):
    req = urllib.request.Request(API, data=json.dumps({"query": q, "variables": v or {}}).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + os.environ["BUFFER_TOKEN"]})
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e: return {"http": e.code, "body": e.read().decode()[:2000]}
def campos(t):
    d = gql('query($n:String!){ __type(name:$n){ fields{ name type{ name kind ofType{ name kind } } } } }', {"n": t})
    return d
for t in ["Post", "PostError", "Error"]:
    print("TIPO", t, json.dumps(campos(t), ensure_ascii=False)[:3000])
hecho = json.loads(Path("hecho.json").read_text(encoding="utf-8"))
ids = [(k, v["post"]) for k, v in sorted(hecho.items(), key=lambda x: x[1]["cuando"]) if "2026-12-1" in v["cuando"]]
for k, pid in ids:
    for q in ['query($i:PostId!){ post(input:{id:$i}){ id status dueAt sentAt error{ message } } }',
              'query($i:PostId!){ post(input:{id:$i}){ id status dueAt error } }',
              'query($i:PostId!){ post(input:{id:$i}){ id status dueAt } }']:
        d = gql(q, {"i": pid})
        if not d.get("errors") and "http" not in d: break
    print(k, json.dumps(d, ensure_ascii=False)[:800])
