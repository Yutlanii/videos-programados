"""Diagnóstico de YouTube en Buffer: límites diarios del canal y todas sus publicaciones cercanas."""
import json
from programar import gql, canales

def tipo(n):
    q = 'query($n: String!) { __type(name: $n) { kind fields { name type { name kind ofType { name kind ofType { name kind ofType { name } } } } } inputFields { name type { name kind ofType { name kind ofType { name } } } } enumValues { name } possibleTypes { name } } }'
    return gql(q, {"n": n})["__type"]

for n in ("DailyPostingLimitsInput", "DateTimeFilterInput", "PostsSortInput", "PostSortInput"):
    t = tipo(n)
    if t:
        print(n, json.dumps([(x["name"], x["type"]) for x in (t.get("inputFields") or [])])[:600], [x["name"] for x in (t.get("enumValues") or [])])
q = 'query { __type(name: "Query") { fields { name type { name kind ofType { name kind ofType { name kind ofType { name } } } } } } }'
for f in gql(q)["__type"]["fields"]:
    if f["name"] == "dailyPostingLimits":
        print("dailyPostingLimits ->", json.dumps(f["type"]))
        def nombre(t):
            while t and not t.get("name"):
                t = t.get("ofType")
            return t["name"] if t else None
        rt = tipo(nombre(f["type"]))
        print("  tipo", rt.get("kind"), [x["name"] for x in rt.get("fields") or []], [x["name"] for x in rt.get("possibleTypes") or []])
        for f2 in rt.get("fields") or []:
            st = tipo(nombre(f2["type"])) if nombre(f2["type"]) not in ("String", "Int", "Boolean", "DateTime", "ID") else None
            if st:
                print("   ", f2["name"], "->", nombre(f2["type"]), [x["name"] for x in st.get("fields") or []])
yt = canales()["youtube"]
org = gql("query { account { organizations { id } } }")["account"]["organizations"][0]["id"]
q = """query($o: OrganizationId!, $c: [ChannelId!]) { posts(first: 80, input: {organizationId: $o, filter: {channelIds: $c, dueAt: {start: "2026-12-26T00:00:00Z", end: "2027-01-12T00:00:00Z"}}}) {
      edges { node { id status dueAt sentAt createdAt text error { message } } } } }"""
try:
    for e in gql(q, {"o": org, "c": [yt["id"]]})["posts"]["edges"]:
        n = e["node"]
        print("POST", n["dueAt"], n["status"], n["sentAt"], n["createdAt"], n["id"], (n["text"] or "")[:35].replace("\n", " "), (n["error"] or {}).get("message", "")[:50])
except Exception as ex:
    print("posts falló:", str(ex)[:400])
