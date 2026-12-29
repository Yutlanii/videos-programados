"""Estadísticas de lo publicado (desde Buffer): imprime ESTAD <json> por publicación enviada."""
import json
from programar import gql, AQUI

def tipo(n):
    q = 'query($n: String!) { __type(name: $n) { kind fields { name type { name kind ofType { name kind ofType { name kind ofType { name } } } } } possibleTypes { name } } }'
    return gql(q, {"n": n})["__type"]

def nombre(t):
    while t and not t.get("name"):
        t = t.get("ofType")
    return t["name"] if t else None

pf = {f["name"]: f for f in tipo("Post")["fields"]}
mt = nombre(pf["metrics"]["type"])
T = tipo(mt)
print("metrics:", mt, T["kind"], [(f["name"], nombre(f["type"])) for f in T.get("fields") or []], [p["name"] for p in T.get("possibleTypes") or []])
sub = []
for f in T.get("fields") or []:
    n = nombre(f["type"])
    if n in ("String", "Int", "Float", "Boolean", "DateTime", "ID") or (tipo(n) or {}).get("kind") == "ENUM":
        sub.append(f["name"])
    else:
        st = tipo(n)
        print("  ", f["name"], n, [(g["name"], nombre(g["type"])) for g in st.get("fields") or []])
        sub.append(f["name"] + " { " + " ".join(g["name"] for g in st.get("fields") or [] if nombre(g["type"]) in ("String", "Int", "Float", "Boolean", "DateTime", "ID") or (tipo(nombre(g["type"])) or {}).get("kind") == "ENUM") + " }")
sel = " ".join(sub)
hecho = json.loads((AQUI / "hecho.json").read_text(encoding="utf-8"))
for k, v in sorted(hecho.items(), key=lambda x: x[1]["cuando"]):
    try:
        p = gql("query($i: PostId!) { post(input: {id: $i}) { status sentAt metricsUpdatedAt metrics { " + sel + " } } }", {"i": v["post"]})["post"]
    except Exception as e:
        p = {"err": str(e)[:200]}
    if p and p.get("status") == "sent":
        print("ESTAD", json.dumps({"clave": k, **p}, ensure_ascii=False))
