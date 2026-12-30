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


def esperar_publicado(url, item, maximo=480):
    """GitHub Pages tarda unos minutos en servir un video nuevo: espera a que el tamaño servido sea el del repositorio,
    para que Buffer no se lleve la versión anterior."""
    import time
    local = (AQUI / item["video"]).stat().st_size if (AQUI / item["video"]).exists() else None
    t0 = time.time()
    while local and time.time() - t0 < maximo:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=30) as r:
                if int(r.headers.get("Content-Length", -1)) == local:
                    return
        except Exception:
            pass
        time.sleep(20)
    if local:
        print(f"  (aviso: {url} aún no muestra el tamaño nuevo)")


def programar(item, red, canal, cuando):
    url = f"{CFG['url_base'].rstrip('/')}/{item['video']}"
    esperar_publicado(url, item)
    aviso = red == "youtube" and modo_yt() == "aviso"  # Notify Me: Buffer te manda el video al celular y lo subes tú
    i = {"channelId": canal["id"], "text": item["texto"], "schedulingType": "notification" if aviso else "automatic", "mode": "customScheduled",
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


ESTADO_F = AQUI / "estado.json"  # {"youtube_min": N}: minutos que se recorre YouTube tras chocar con su límite diario


def modo_yt():
    """auto = Buffer publica solo (plan de pago) · aviso = Notify Me (te avisa al celular) · pausa = no se programa YouTube."""
    return json.loads(ESTADO_F.read_text(encoding="utf-8")).get("youtube_modo", "auto") if ESTADO_F.exists() else "auto"


def desfase_yt():
    return json.loads(ESTADO_F.read_text(encoding="utf-8")).get("youtube_min", 0) if ESTADO_F.exists() else 0


PLAN_YT = {}  # {id: datetime} lo llena planear_youtube()


def hora_red(item, red):
    """YouTube va según la fila de planear_youtube(); las demás redes, a la hora de la cola."""
    base = dt.datetime.fromisoformat(item["cuando_utc"])
    if red == "youtube":
        return PLAN_YT.get(item["id"], base + dt.timedelta(minutes=desfase_yt()))
    return base


# ------------------------------------------------------------------ fila de YouTube
# Buffer (plan gratis) deja 1 Short de YouTube cada 24 h MÓVILES, contadas al segundo desde que el anterior se envió
# de verdad. Con una hora fija diaria, basta que Buffer envíe uno unos segundos tarde para que el siguiente se rechace.
# Por eso YouTube funciona como una fila: cada Short va al menos 24 h + MARGEN después del anterior; si eso lo empuja
# más de TOLERANCIA después de su hora preferida, pasa al día siguiente (y los demás se recorren un día). Nunca se
# pierde un video: si Buffer rechaza o falla uno, en la siguiente corrida vuelve a la fila en su lugar.
MARGEN_YT = dt.timedelta(minutes=2)
TOLERANCIA_YT = dt.timedelta(minutes=90)


def estado_post(pid):
    try:
        return gql("query($i: PostId!) { post(input: {id: $i}) { status sentAt dueAt error { message } } }", {"i": pid})["post"] or {}
    except Exception as e:
        print(f"  (no se pudo revisar {pid}: {e})")
        return {}


def en_pausa_yt(ahora):
    p = json.loads(ESTADO_F.read_text(encoding="utf-8")).get("youtube_pausa_hasta") if ESTADO_F.exists() else None
    return bool(p) and ahora < dt.datetime.fromisoformat(p.replace("Z", "+00:00"))


def planear_youtube(cola, hecho, ahora):
    """Calcula PLAN_YT y limpia de hecho.json los Shorts de YouTube que fallaron (vuelven a la fila)."""
    ultimo = None
    for clave, v in list(hecho.items()):
        if not clave.endswith("|youtube"):
            continue
        c = dt.datetime.fromisoformat(v["cuando"])
        if v.get("enviado"):
            t = dt.datetime.fromisoformat(v["enviado"])
            ultimo = max(ultimo or t, t)
            continue
        if c > ahora + dt.timedelta(minutes=20) or c < ahora - dt.timedelta(days=4) or v.get("reintento", 0) >= 2:
            continue  # futuro, muy viejo, o ya marcado para subir a mano
        p = estado_post(v["post"])
        if p.get("status") == "sent" and p.get("sentAt"):
            v["enviado"] = p["sentAt"].replace("Z", "+00:00")
            t = dt.datetime.fromisoformat(v["enviado"])
            ultimo = max(ultimo or t, t)
        elif p.get("status") == "error":
            msg = (p.get("error") or {}).get("message", "")
            print(f"  YouTube {clave} falló en Buffer ({msg[:70]}): vuelve a la fila")
            try:
                gql(DEL, {"i": {"id": v["post"]}})
            except Exception:
                pass
            hecho.pop(clave)
    t_min = (ultimo + dt.timedelta(hours=24) + MARGEN_YT) if ultimo else ahora
    t_min = max(t_min, ahora + dt.timedelta(minutes=25))
    pausa = json.loads(ESTADO_F.read_text(encoding="utf-8")).get("youtube_pausa_hasta") if ESTADO_F.exists() else None
    if pausa:  # Buffer anunció una pausa de YouTube (status.buffer.com): nada antes de esa hora
        t_min = max(t_min, dt.datetime.fromisoformat(pausa.replace("Z", "+00:00")))
    print(f"  último Short enviado: {ultimo.isoformat() if ultimo else '—'}; el siguiente no antes de {t_min.isoformat()}")
    pendientes = [i for i in cola if "youtube" in i["redes"]
                  and not hecho.get(f"{i['id']}|youtube", {}).get("enviado")
                  and not (f"{i['id']}|youtube" in hecho and dt.datetime.fromisoformat(hecho[f"{i['id']}|youtube"]["cuando"]) <= ahora + dt.timedelta(minutes=20))
                  and dt.datetime.fromisoformat(i["cuando_utc"]) > ahora - dt.timedelta(days=4)]
    pendientes.sort(key=lambda i: i["cuando_utc"])
    if modo_yt() == "aviso":  # Notify Me no tiene el límite de 24 h: cada uno a su hora; los atrasados, uno cada 30 min desde ya
        siguiente = ahora + dt.timedelta(minutes=30)
        for it in pendientes:
            pref = dt.datetime.fromisoformat(it["cuando_utc"]) + dt.timedelta(minutes=desfase_yt())
            if pref < siguiente:
                pref, siguiente = siguiente.replace(second=0, microsecond=0), siguiente + dt.timedelta(minutes=30)
            PLAN_YT[it["id"]] = pref
        return
    for it in pendientes:
        pref = dt.datetime.fromisoformat(it["cuando_utc"]) + dt.timedelta(minutes=desfase_yt())
        while max(pref, t_min) > pref + TOLERANCIA_YT:
            pref += dt.timedelta(days=1)
        slot = max(pref, t_min).replace(second=0, microsecond=0)
        if slot < max(pref, t_min):
            slot += dt.timedelta(minutes=1)
        PLAN_YT[it["id"]] = slot
        t_min = slot + dt.timedelta(hours=24) + MARGEN_YT
    for it in pendientes[:12]:
        base = dt.datetime.fromisoformat(it["cuando_utc"])
        atraso = (PLAN_YT[it["id"]] - base).total_seconds() / 3600
        print(f"  fila YouTube: {it['id']} → {PLAN_YT[it['id']].isoformat()} ({atraso:+.1f} h respecto a su fecha)")


DEL = """mutation($i: DeletePostInput!) { deletePost(input: $i) { __typename ... on DeletePostSuccess { id } } }"""


def firma(item):
    return hashlib.sha1((item.get("titulo", "") + "\n" + item["texto"]).encode("utf-8")).hexdigest()[:12]


def firma_video(item):
    v = AQUI / item["video"]
    return str(v.stat().st_size) if v.exists() else ""


def reacomodar(cola, hecho, ahora):
    """Si un video cambió de fecha, de texto/título o de archivo, salió de la cola o perdió una red, se borra de Buffer lo ya programado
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
        if it and "firma_video" not in v:
            v["firma_video"] = firma_video(it)  # ídem con el archivo de video
        if (it and it["cuando_utc"] == v.get("base", v["cuando"]) and v["cuando"] == hora_red(it, red).isoformat()
                and red in it["redes"] and v["firma"] == firma(it)
                and v["firma_video"] == firma_video(it)):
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
        if not p or p["status"] != "error" or vid not in por_id or red not in C or red == "youtube":
            continue
        msg = (p.get("error") or {}).get("message", "")
        limite_yt = red == "youtube" and "daily posting limit" in msg and ahora - cuando < dt.timedelta(hours=12)
        if limite_yt:
            # chocó con la de ayer por segundos: se publica ya (pasaron más de 24 h) y desde hoy YouTube va más tarde
            nuevo = (ahora + dt.timedelta(minutes=8)).replace(second=0, microsecond=0)
            base = dt.datetime.fromisoformat(v.get("base", por_id[vid]["cuando_utc"]))
            mins = int((nuevo - base).total_seconds() // 60) + 5
            ESTADO_F.write_text(json.dumps({"youtube_min": mins}), encoding="utf-8")
            print(f"  YouTube se recorre {mins} min después de la hora normal desde ahora")
        else:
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
    C = canales()
    print("Canales en Buffer:", {k: v["displayName"] for k, v in C.items()})
    reintentar(cola, hecho, C, ahora)  # Facebook/TikTok; YouTube lo maneja su fila
    planear_youtube(cola, hecho, ahora)
    reacomodar(cola, hecho, ahora)
    nuevos, errores, yt_apagado = 0, 0, False
    for item in cola:
        for red in item["redes"]:
            clave = f"{item['id']}|{red}"
            if clave in hecho:
                continue
            if red == "youtube" and (item["id"] not in PLAN_YT or en_pausa_yt(ahora) or modo_yt() == "pausa"):
                continue
            cuando = hora_red(item, red)
            if not (ahora + dt.timedelta(minutes=20) < cuando <= limite):
                continue
            if red not in C:
                print(f"  (sin canal de {red} en Buffer: se salta {item['id']})")
                continue
            try:
                pid = programar(item, red, C[red], cuando)
                hecho[clave] = {"post": pid, "cuando": cuando.isoformat(), "base": item["cuando_utc"], "programado": ahora.isoformat(),
                                "firma": firma(item), "firma_video": firma_video(item)}
                nuevos += 1
                print(f"  programado {item['id']} en {red} para {cuando.isoformat()}")
            except Exception as e:  # sigue con los demás; el siguiente día lo reintenta
                if red == "youtube" and "not available on the Free plan" in str(e):
                    yt_apagado = True  # Buffer apagó YouTube automático en el plan gratis: no es una falla de este programa
                    continue
                errores += 1
                print(f"  ERROR {item['id']} en {red}: {e}")
    hecho_f.write_text(json.dumps(hecho, ensure_ascii=False, indent=1), encoding="utf-8")
    if yt_apagado:
        print("  AVISO: Buffer no permite YouTube automático en el plan gratis. Opciones en estado.json → youtube_modo: "
              "'aviso' (Notify Me al celular), 'pausa' (no programar YouTube) o 'auto' con plan de pago.")
    print(f"Listo: {nuevos} nuevas, {errores} errores")
    if errores and not nuevos:
        sys.exit(1)


if __name__ == "__main__":
    main()
