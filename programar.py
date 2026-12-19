"""Corre en GitHub Actions (todos los días). Lee cola.json y programa en Buffer las publicaciones de los
próximos DIAS días que todavía no están programadas. Buffer las publica a su hora desde sus servidores:
la PC puede estar apagada.

Secreto necesario en el repositorio: BUFFER_TOKEN (clave de https://publish.buffer.com/settings/api).
"""
import datetime as dt
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

API = "https://api.buffer.com"
AQUI = Path(__file__).resolve().parent
CFG = json.loads((AQUI / "config.json").read_text(encoding="utf-8"))
DIAS = CFG.get("dias_adelante", 28)  # el plan gratis de Buffer permite 10 programadas por canal


def gql(query, variables=None):
    req = urllib.request.Request(API, data=json.dumps({"query": query, "variables": variables or {}}).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + os.environ["BUFFER_TOKEN"]})
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.loads(r.read())
    if d.get("errors"):
        raise RuntimeError(json.dumps(d["errors"], ensure_ascii=False))
    return d["data"]


def canales():
    orgs = gql("query { account { organizations { id name } } }")["account"]["organizations"]
    out = {}
    for o in orgs:
        q = "query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id service type displayName isDisconnected } }"
        for c in gql(q, {"o": o["id"]})["channels"]:
            if c["isDisconnected"]:
                continue
            if c["service"] == "facebook" and c["type"] == "group":
                continue  # en grupos Buffer solo manda recordatorio
            out.setdefault(c["service"], c)
    return out


MUT = """mutation($i: CreatePostInput!) { createPost(input: $i) {
  ... on PostActionSuccess { post { id dueAt } }
  ... on MutationError { message } } }"""


def programar(item, red, canal, cuando):
    url = f"{CFG['url_base'].rstrip('/')}/{item['video']}"
    i = {"channelId": canal["id"], "text": item["texto"], "schedulingType": "automatic", "mode": "customScheduled",
         "dueAt": cuando.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
         "assets": [{"video": {"url": url, "metadata": {"thumbnailOffset": int(CFG.get("miniatura_ms", 1500))}}}]}
    if red == "youtube":
        i["metadata"] = {"youtube": {"title": item["titulo"][:100], "privacy": "public", "categoryId": "27", "madeForKids": False, "type": "short"}}  # 27 = Educación
    elif red == "facebook":
        i["metadata"] = {"facebook": {"type": "reel"}}
    elif red == "tiktok":
        i["metadata"] = {"tiktok": {"isAiGenerated": bool(CFG.get("tiktok_contenido_ia", False))}}
    r = gql(MUT, {"i": i})["createPost"]
    if "post" not in r:
        raise RuntimeError(r.get("message", r))
    return r["post"]["id"]


DEL = """mutation($i: DeletePostInput!) { deletePost(input: $i) { __typename ... on DeletePostSuccess { id } } }"""


def firma(item):
    return hashlib.sha1((item.get("titulo", "") + "\n" + item["texto"]).encode("utf-8")).hexdigest()[:12]


def reacomodar(cola, hecho, ahora):
    """Si un video cambió de fecha o de texto/título, salió de la cola o perdió una red, se borra de Buffer lo ya programado
    (solo si aún no se publica) para que main() lo vuelva a programar en su fecha nueva."""
    por_id = {i["id"]: i for i in cola}
    borrados = 0
    for clave in list(hecho):
        vid, red = clave.split("|")
        v = hecho[clave]
        if dt.datetime.fromisoformat(v["cuando"]) <= ahora + dt.timedelta(minutes=20):
            continue  # ya publicado o a punto de publicarse: no se toca
        if v.get("reintento"):
            continue  # reintento de una publicación que falló: tiene su propia fecha
        it = por_id.get(vid)
        if it and "firma" not in v:
            v["firma"] = firma(it)  # publicaciones viejas: se toma el texto actual como referencia
        if it and it["cuando_utc"] == v["cuando"] and red in it["redes"] and v["firma"] == firma(it):
            continue
        try:
            r = gql(DEL, {"i": {"id": v["post"]}})["deletePost"]
            if r.get("__typename") != "DeletePostSuccess":
                raise RuntimeError(r)
            hecho.pop(clave)
            borrados += 1
            print(f"  quitado de Buffer {clave} (antes {v['cuando']}); se reprograma si sigue en la cola")
        except Exception as e:
            print(f"  ERROR al quitar {clave}: {e}")
    return borrados


ESTADO = "query($i: PostId!) { post(input: {id: $i}) { status error { message } } }"
HORA_REINTENTO_UTC = 19  # 13:00 en México: lejos de la publicación normal de las 19:00


def reintentar(cola, hecho, C, ahora):
    """Si Buffer no pudo publicar algo de los últimos 3 días (p. ej. límite diario de YouTube), lo vuelve
    a programar para las 13:00 (México) del siguiente día posible. Máximo 2 reintentos por publicación."""
    por_id = {i["id"]: i for i in cola}
    for clave in list(hecho):
        vid, red = clave.split("|")
        v = hecho[clave]
        cuando = dt.datetime.fromisoformat(v["cuando"])
        if not (ahora - dt.timedelta(days=3) < cuando <= ahora) or v.get("reintento", 0) >= 2:
            continue
        try:
            p = gql(ESTADO, {"i": v["post"]})["post"]
        except Exception as e:
            print(f"  (no se pudo revisar {clave}: {e})")
            continue
        if not p or p["status"] != "error" or vid not in por_id or red not in C:
            continue
        nuevo = ahora.replace(hour=HORA_REINTENTO_UTC, minute=0, second=0, microsecond=0)
        while nuevo <= ahora + dt.timedelta(minutes=30):
            nuevo += dt.timedelta(days=1)
        try:
            pid = programar(por_id[vid], red, C[red], nuevo)
            hecho[clave] = {"post": pid, "cuando": nuevo.isoformat(), "programado": ahora.isoformat(),
                            "reintento": v.get("reintento", 0) + 1, "fallo": (p.get("error") or {}).get("message", "")}
            print(f"  REINTENTO {clave}: falló ({hecho[clave]['fallo'][:80]}); reprogramado para {nuevo.isoformat()}")
        except Exception as e:  # p. ej. Buffer solo deja 1 publicación de YouTube por día: queda para subirlo a mano
            v.update({"reintento": 2, "fallo": (p.get("error") or {}).get("message", ""), "reintento_error": str(e)[:200]})
            print(f"  ERROR al reintentar {clave}: {e} -> súbelo a mano")


def main():
    cola = json.loads((AQUI / "cola.json").read_text(encoding="utf-8"))
    hecho_f = AQUI / "hecho.json"
    hecho = json.loads(hecho_f.read_text(encoding="utf-8")) if hecho_f.exists() else {}
    ahora = dt.datetime.now(dt.timezone.utc)
    limite = ahora + dt.timedelta(days=DIAS)
    reacomodar(cola, hecho, ahora)
    C = canales()
    print("Canales en Buffer:", {k: v["displayName"] for k, v in C.items()})
    reintentar(cola, hecho, C, ahora)
    nuevos, errores = 0, 0
    for item in cola:
        cuando = dt.datetime.fromisoformat(item["cuando_utc"])
        if not (ahora + dt.timedelta(minutes=20) < cuando <= limite):
            continue
        for red in item["redes"]:
            clave = f"{item['id']}|{red}"
            if clave in hecho:
                continue
            if red not in C:
                print(f"  (sin canal de {red} en Buffer: se salta {item['id']})")
                continue
            try:
                pid = programar(item, red, C[red], cuando)
                hecho[clave] = {"post": pid, "cuando": item["cuando_utc"], "programado": ahora.isoformat(),
                                "firma": firma(item)}
                nuevos += 1
                print(f"  programado {item['id']} en {red} para {item['cuando_utc']}")
            except Exception as e:  # sigue con los demás; el siguiente día lo reintenta
                errores += 1
                print(f"  ERROR {item['id']} en {red}: {e}")
    hecho_f.write_text(json.dumps(hecho, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Listo: {nuevos} nuevas, {errores} errores")
    if errores and not nuevos:
        sys.exit(1)


if __name__ == "__main__":
    main()
