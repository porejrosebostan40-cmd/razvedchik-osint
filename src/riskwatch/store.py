import hashlib, json, os, time
from urllib.parse import urlparse
from .config import SETTINGS

MAX_EVENTS = 3000
MAX_DECISIONS = 500
MAX_FORECASTS = SETTINGS.max_forecasts
AI_INTERVAL_SECONDS = 3600
SEARCH_ENGINE_DOMAINS=('duckduckgo.com','bing.com','google.com','yandex.ru','yandex.com')

def _valid_event(e):
    try:
        d=urlparse(str(e.get('url',''))).netloc.lower().split(':')[0].removeprefix('www.')
    except Exception:
        return False
    return bool(d) and d not in SEARCH_ENGINE_DOMAINS and not any(d.endswith('.'+x) for x in SEARCH_ENGINE_DOMAINS)

class Store:
    def __init__(self,path=None):
        self.path=path or os.getenv("RISKWATCH_STATE","riskwatch_state.json")
        try:
            with open(self.path,encoding="utf-8") as f: self.data=json.load(f)
        except (FileNotFoundError,json.JSONDecodeError):
            self.data={"events":{},"decisions":[],"forecasts":[],"last_ai_ts":0}
        self.data.setdefault("events",{})
        self.data.setdefault("decisions",[])
        self.data.setdefault("forecasts",[])
        self.data.setdefault("last_ai_ts",0)
        self.data.setdefault("regional_cursor",0)
        self.data.setdefault("regional_cycle",0)
        self.data.setdefault("telemetry",[])

    def get_meta(self,key,default=None):
        return self.data.get(key,default)

    def set_meta(self,key,value):
        self.data[key]=value
        self._save()

    def add_events(self,events):
        n=0
        for e in events:
            if not _valid_event(e):
                continue
            eid=hashlib.sha256((e.get('url','')+'|'+e.get('title','')).encode()).hexdigest()
            if eid not in self.data["events"]:
                discovered_ts = time.time()
                self.data["events"][eid] = {**e, "ts": discovered_ts, "discovered_ts": discovered_ts}
                n += 1
            else:
                existing = self.data["events"][eid]
                existing.setdefault("discovered_ts", existing.get("ts", time.time()))
                for key in ("published_ts", "published", "published_source", "date", "source", "snippet", "region", "kind", "query"):
                    if not existing.get(key) and e.get(key):
                        existing[key] = e[key]
        if len(self.data["events"]) > MAX_EVENTS:
            keep=sorted(self.data["events"].items(),key=lambda kv:kv[1].get("ts",0))[-MAX_EVENTS:]
            self.data["events"]=dict(keep)
        self._save(); return n

    def recent(self,limit=120):
        events=[e for e in self.data["events"].values() if _valid_event(e)]
        return sorted(events,key=lambda x:x.get("ts",0))[-limit:]

    def ai_due(self, now=None):
        return (now or time.time()) - float(self.data.get("last_ai_ts",0)) >= AI_INTERVAL_SECONDS

    def reserve_ai_attempt(self, now=None):
        self.data["last_ai_ts"] = now or time.time()
        self._save()

    def last_decision(self):
        return self.data["decisions"][-1] if self.data["decisions"] else None

    def save_decision(self,d):
        self.data["decisions"].append({"ts":time.time(),**d})
        self.data["decisions"]=self.data["decisions"][-MAX_DECISIONS:]
        self._save()

    def forecasts(self):
        original = self.data["forecasts"]
        trimmed = original[-MAX_FORECASTS:]
        if len(trimmed) != len(original):
            self.data["forecasts"] = trimmed
            self._save()
        return self.data["forecasts"]

    def telemetry(self):
        return list(self.data.get("telemetry", []))

    def record_telemetry(self, snapshot):
        self.data.setdefault("telemetry", []).append(dict(snapshot))
        self.data["telemetry"] = self.data["telemetry"][-2000:]
        self._save()

    def save_forecast(self,record):
        self.data["forecasts"].append({**record,"created_ts":record.get("created_ts",time.time())})
        self.data["forecasts"]=self.data["forecasts"][-MAX_FORECASTS:]
        self._save()

    def replace_forecasts(self,records):
        self.data["forecasts"]=list(records)[-MAX_FORECASTS:]
        self._save()

    def _save(self):
        tmp=self.path+'.tmp'
        with open(tmp,'w',encoding="utf-8") as f:
            json.dump(self.data,f,ensure_ascii=False,indent=2)
        os.replace(tmp,self.path)
