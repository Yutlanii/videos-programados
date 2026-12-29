"""Diagnóstico de YouTube en Buffer: lista TODAS las publicaciones del canal (no solo las nuestras)."""
import datetime as dt, json
from programar import gql, canales

def tipo(n):
    q = 'query($n: String!) { __type(name: $n) { fields { name args { name type { name kind ofType { name kind ofType { name } } } } } inputFields { name type { name kind ofType { name kind ofType { name } } } } enumValues { name } } }'
    return gql(q, {"n": n})["__type"]

Q = tipo("Query")
for f in Q["fields"]:
    if "post" in f["name"].lower():
        print("Query.", f["name"], [(a["name"], json.dumps(a["type"])) for a in f["args"]])
for n in ("PostsInput", "PostsFiltersInput", "PostFiltersInput", "PostStatus"):
    t = tipo(n)
    if t:
        print(n, [x["name"] for x in (t.get("inputFields") or [])], [x["name"] for x in (t.get("enumValues") or [])])
yt = canales()["youtube"]
org = gql("query { account { organizations { id } } }")["account"]["organizations"][0]["id"]
for st in (["scheduled"], ["error"], ["sent"]):
    try:
        q = """query($o: OrganizationId!, $c: [ChannelId!], $s: [PostStatus!]) { posts(first: 60, input: {organizationId: $o, filter: {channelIds: $c, status: $s}}) {
              edges { node { id status dueAt sentAt createdAt text error { message } } } } }"""
        d = gql(q, {"o": org, "c": [yt["id"]], "s": st})
        for e in d["posts"]["edges"]:
            n = e["node"]
            if n["dueAt"] and n["dueAt"] > "2026-12-20":
                print(st[0], n["dueAt"], n["status"], n["sentAt"], n["createdAt"], (n["text"] or "")[:40].replace("\n", " "), (n["error"] or {}).get("message", "")[:60])
    except Exception as ex:
        print("posts query falló:", str(ex)[:300])
