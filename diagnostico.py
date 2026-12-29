"""Diagnóstico de YouTube en Buffer: estado de cada publicación reciente/próxima y campos disponibles."""
import datetime as dt, json
from programar import gql, canales, AQUI

def campos(tipo):
    q = 'query($n: String!) { __type(name: $n) { fields { name type { name kind ofType { name } } } } }'
    t = gql(q, {"n": tipo})["__type"]
    return [f["name"] for f in (t or {}).get("fields") or []]

print("Post:", campos("Post"))
print("Channel:", campos("Channel"))
C = canales()
yt = C.get("youtube")
print("canal youtube:", json.dumps(yt, ensure_ascii=False))
pf = campos("Post")
extra = " ".join(f for f in ("dueAt", "sentAt", "createdAt", "updatedAt") if f in pf)
hecho = json.loads((AQUI / "hecho.json").read_text(encoding="utf-8"))
ahora = dt.datetime.now(dt.timezone.utc)
for k, v in sorted(hecho.items(), key=lambda x: x[1]["cuando"]):
    c = dt.datetime.fromisoformat(v["cuando"])
    if not k.endswith("youtube") or not (ahora - dt.timedelta(days=6) < c < ahora + dt.timedelta(days=9)):
        continue
    try:
        p = gql("query($i: PostId!) { post(input: {id: $i}) { status " + extra + " error { message } } }", {"i": v["post"]})["post"]
    except Exception as e:
        p = {"err": str(e)[:200]}
    print(k, v["cuando"], json.dumps(p, ensure_ascii=False)[:400])
