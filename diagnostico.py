"""Diagnóstico: límite diario de YouTube en Buffer, día por día."""
import datetime as dt, json
from programar import gql, canales
C = canales()
ids = [C[r]["id"] for r in ("youtube", "facebook", "tiktok") if r in C]
print("zona horaria canal youtube:", gql('query($i: ChannelId!) { channel(input: {id: $i}) { timezone } }', {"i": C["youtube"]["id"]}) if True else "")
q = "query($i: DailyPostingLimitsInput!) { dailyPostingLimits(input: $i) { channelId isAtLimit limit scheduled sent } }"
d0 = dt.datetime(2026, 12, 26, 12, tzinfo=dt.timezone.utc)
for k in range(16):
    d = d0 + dt.timedelta(days=k)
    try:
        r = gql(q, {"i": {"channelIds": [C["youtube"]["id"]], "date": d.strftime("%Y-%m-%dT%H:%M:%S.000Z")}})["dailyPostingLimits"]
        print("LIM", d.date(), json.dumps(r))
    except Exception as e:
        print("LIM", d.date(), "falló", str(e)[:300])
