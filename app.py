"""Rapid Group LR - bolkar Parcel Booking / LR bharein, Bill, Register, Reports aur Truck Report.
Mic -> Gemini (awaaz se fields) -> form -> database -> PDF (Rapid Group ka apna format)."""
import base64, datetime as dt, difflib, hashlib, hmac, io, json, os, re, sqlite3, zlib
from urllib.parse import quote
import pandas as pd
import streamlit as st
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

st.set_page_config(page_title="Rapid Group LR", page_icon="🚚", layout="centered")
try:
    S = dict(st.secrets)
except Exception:
    S = {}
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "lr.db")
LOGO = os.path.join(HERE, "logo.png")
SIGN = os.path.join(HERE, "signature.png")     # Company Details se upload hota hai
STAMP = os.path.join(HERE, "stamp.png")        # rubber stamp (bill par)
GUJ_TERMS = os.path.join(HERE, "gujarati_terms.pdf")   # Gujarati "Nondh" - Rapid Group ki asli copy se
PW_ROW = "__APP_PASSWORD__"
CFG_ROW = "__COMPANY_CFG__"
TABLE = re.sub(r"[^A-Za-z0-9_]", "", str(S.get("SUPABASE_TABLE", ""))) or "lr_rapid"

# Rapid Group ki details (Company Details page se kabhi bhi badal sakte hain)
DEFAULTS = {
    "COMPANY_NAME": "RAPID GROUP",
    "PAN": "ABFFR4789P",
    "GSTIN": "24ABFFR4789P1ZB",
    "ISO": "ISO 9001:2015",
    "IEC": "ABFFR4789P",
    "UDYAM": "UDYAM-GJ-24-0096209",
    "MOBILES": "7046887569, 9574887569, 9723969848, 8866396939",
    "EMAIL": "rapidgroupbaroda@gmail.com",
    "WEBSITE": "rapidgroup4u.in",
    "COMPANY_ADDRESS": "F-14, Priyadarshini Complex, Makarpura Road, Vadodara-390 010 GUJARAT",
    "ADDRESS2": "G-12, Swastik Chembers, Besides Depot, Makarpura Road, Vadodara-390010 GUJARAT",
    "BRANCH": '"VEENA", D-1303, Jesalpark, Ambicanagar, Odhav, Ahmedabad-382 415 GUJARAT',
    "LR_PREFIX": "RGP",
    "LR_START": "1001",
    "LR_COPIES": "SENDER COPY,RECEIVER COPY,DRIVER COPY,OFFICE COPY",
    "BILL_PREFIX": "RG/",
    "BILL_START": "1",
    "BILL_COPIES": "ORIGINAL FOR RECIPIENT",
}
TERMS = [
    "1. Booking goods implies that both the consignor and consignee have read and fully agreed to all company terms.",
    "2. Consignors must include all required legal invoices, obtain permits, declare actual values, and strictly avoid booking prohibited or hazardous materials.",
    "3. Clients must properly pack goods; the transporter is not liable for leakage, breakage, spoilage, or time-sensitive cargo.",
    "4. The transporter utilizes road transport and is completely exempt from liability for losses caused by uncontrollable events like theft, accidents, or natural disasters.",
    "5. Demurrage Charges: Delivery must be collected within 3 days of arrival, or a demurrage fee of ₹50 per day per parcel applies.",
    "6. Unclaimed Cargo: Uncollected goods remaining in the warehouse after 15 days from booking may be sold by the company to recover due charges.",
    "7. Government Detentions: The company holds no responsibility if authorities detain goods, and clients must indemnify the transporter for any resulting costs.",
    "8. Maximum Liability: Company liability for any loss, damage, or missing consignment is strictly capped at the freight value or ₹500, whichever is less.",
    "9. Complaints & Jurisdiction: All transport complaints must reach the head office within 7 days, and any legal disputes are subject exclusive to Vadodara jurisdiction.",
]

# ---------- LR ke khane ----------
MAXI, MAXD = 8, 5            # ek LR mein max item lines / document lines
WHO = ("consignor", "consignee", "billto")
WHO_LABEL = {"consignor": "Sender", "consignee": "Receiver", "billto": "Bill To"}
PF = ("mob", "mob2", "addr", "city", "state", "gst")   # party ke baaki khane
CHARGES = [("c_pickup", "PICKUP CHARGE"), ("c_pickup_hamali", "PICKUP HAMALI"), ("c_off_hamali", "OFF HAMALI"),
           ("c_delivery", "DELIVERY CHARGES"), ("c_delivery_hamali", "DELIVERY HAMALI"), ("freight", "FREIGHT"),
           ("c_bilty", "BILTY CHARGES"), ("c_doc", "DOC CHARGES"), ("c_eway", "EWAY BILL"), ("c_pod", "POD"),
           ("c_fuel", "FUEL CHARGE"), ("c_other", "OTHER")]
KEYS = (["lr_no", "frm", "to", "truck", "driver", "driver_mob", "weight", "rate", "advance", "txn", "booked_by", "remark"]
        + [k for k, _ in CHARGES] + list(WHO) + [f"{w}_{f}" for w in WHO for f in PF])
PAY = ["To Pay", "Paid", "TBB"]
MODES = ["BY ROAD", "BY TRAIN", "BY AIR", "BY SEA", ""]
KINDS = ["Sender", "Receiver", "Other"]
KIND_LABEL = {"Sender": "Sender", "Receiver": "Receiver", "Other": "Doosri party"}

# ---------- database ----------
def db():
    c = sqlite3.connect(DB)
    c.execute("create table if not exists settings(k text primary key, v text)")
    c.execute("create table if not exists lr(id integer primary key autoincrement, lr_no text unique, data text, created text, updated text)")
    return c

def _sb():
    u, k = str(S.get("SUPABASE_URL", "")).strip().rstrip("/"), str(S.get("SUPABASE_KEY", "")).strip()
    if not (u and k):
        return None
    h = {"apikey": k, "Content-Type": "application/json"}
    if not k.startswith("sb_"):   # purani (JWT) keys ko Authorization bhi chahiye; naye sb_secret_/sb_publishable_ keys ko nahi
        h["Authorization"] = "Bearer " + k
    return u, h


def storage_mode():
    return f"Supabase (online, table: {TABLE})" if _sb() else "Is computer ki file (lr.db)"

def _chk(r):
    if r.status_code >= 400:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:300]}")


@st.cache_data(ttl=60, show_spinner=False)
def _cfg_online():
    return json.loads(kv_get(CFG_ROW) or "{}")

def cfg(key, default=""):
    """Company Details (saved) -> secrets.toml -> Rapid Group ki default details."""
    if _sb():
        try:
            o = _cfg_online()
            if key in o:
                return str(o[key])
        except Exception:
            pass
    else:
        with db() as c:
            r = c.execute("select v from settings where k=?", (key,)).fetchone()
        if r:
            return str(r[0] or "")
    return str(S.get(key, DEFAULTS.get(key, default)))

def cfg_save(vals):
    if _sb():
        o = json.loads(kv_get(CFG_ROW) or "{}"); o.update(vals)
        kv_set(CFG_ROW, json.dumps(o, ensure_ascii=False)); _cfg_online.clear()
        return
    with db() as c:
        for k, v in vals.items():
            c.execute("insert or replace into settings values(?,?)", (k, v))

def lr_pack(d):
    o = {k: str(d.get(k, "") or "") for k in KEYS + ["date", "ftype", "mode", "bill_kind", "wunit", "runit", "load_date"]}
    o["sign"] = bool(d.get("sign", True)); o["items"] = d.get("items") or []; o["docs"] = d.get("docs") or []
    for k in ("bill", "billed_in", "branch", "by", "upd_by"):   # billed_in: ye LR kisi doosri LR ke bill mein juda hai
        if d.get(k):
            o[k] = d[k]
    return o

def finish(d):
    """List / search / bill ke liye items aur documents ka saar jodta hai."""
    for k in KEYS + ["date", "ftype", "mode", "bill_kind", "load_date"]:
        d.setdefault(k, "")
    d.setdefault("wunit", "KG"); d.setdefault("items", []); d.setdefault("docs", [])
    d["packages"], d["packing"], d["descr"] = items_summary(d["items"])
    uniq = lambda k: ", ".join(dict.fromkeys(x.get(k, "") for x in d["docs"] if x.get(k)))
    d["invoice"], d["value"], d["eway"] = uniq("inv"), uniq("value"), uniq("eway")
    return d

# ---------- USERS aur BRANCHES ----------
# Admin: sab branch dekhta / badalta hai aur users banata hai. User: sirf apni branch.
USERS_KEY = "__USERS_PASSWORD__"   # naam mein PASSWORD hai, isliye backup file mein kabhi nahi jaata
BRANCH_KEY = "__BRANCHES__"
NOBODY = "__none__"
HO = "HO"                          # purana saara data (jismein branch nahi likhi) isi branch ka maana jaata hai

@st.cache_data(ttl=15, show_spinner=False)
def _kv_soft(key):
    """Baar baar padhi jaane wali chhoti rows (users, branches, parties)."""
    return kv_get(key)

def users_get():
    """{user id: {name, branch, admin, on, pw}}. Abhi tak ek hi password tha to wahi 'admin' ka password hai."""
    u = json.loads(_kv_soft(USERS_KEY) or "{}")
    if not u:
        old = pw_get()
        if old:
            u = {"admin": {"name": "Admin", "branch": HO, "admin": True, "on": True, "pw": old, "old": True}}
    return u

def users_put(u):
    kv_set(USERS_KEY, json.dumps({k: {a: b for a, b in v.items() if a != "old"} for k, v in u.items()}, ensure_ascii=False)); _kv_soft.clear()

def branches():
    """{code: {name, lr_prefix, bill_prefix}} - Head Office hamesha."""
    b = json.loads(_kv_soft(BRANCH_KEY) or "{}")
    return {HO: {"name": "Head Office", **(b.get(HO) or {})}, **{k: v for k, v in b.items() if k != HO}}

def branch_name(code):
    return (branches().get(code) or {}).get("name") or code

def branch_of(x):
    """LR (branch) ya payment / register entry (br) kis branch ki hai."""
    return str((x or {}).get("branch") or (x or {}).get("br") or HO)

def cur_user():
    ss = st.session_state
    if not ss.get("auth"):
        return None
    uid = ss.get("uid"); u = users_get().get(uid)
    if not u or not u.get("on", True) or str(u.get("pw"))[-12:] != ss.get("pw_mark"):
        return {"id": uid, "branch": NOBODY, "admin": False}   # ID band / password badla: agla click bhi kuch na dikhaye, na badle
    return dict(u, id=uid)

def is_admin():
    return bool((cur_user() or {}).get("admin"))

def is_super():   # Backup page isi naam se poochta hai
    return is_admin()

def cur_scope():
    """Kis branch ka data dikhana hai. None = sab."""
    ss = st.session_state
    if "_view_scope" in ss:       # party ko bheja gaya link: jis branch se bana tha wahi
        return ss["_view_scope"]
    u = cur_user()
    if not u:
        return None               # LR ka QR (signed link) - login nahi hota
    return (ss.get("adm_branch") or None) if u.get("admin") else str(u.get("branch") or HO)

def my_branch():
    """Nayi entry kis branch mein jaayegi."""
    return cur_scope() or HO

def form_branch():
    return (st.session_state.get("f_branch") or my_branch()) if is_admin() else my_branch()

@st.cache_data(ttl=5, show_spinner=False)
def _lr_rows():
    """Saari branch ki LR: [(data, updated)]. 5 second yaad, save par turant taaza."""
    sb = _sb()
    rows = []
    if sb:
        import requests
        while True:   # Supabase ek baar mein max 1000 deta hai - isliye panno mein laate hain
            r = requests.get(sb[0] + f"/rest/v1/{TABLE}?select=lr_no,data,updated&order=updated.desc,lr_no.asc&limit=1000&offset={len(rows)}", headers=sb[1], timeout=20)
            _chk(r)
            part = r.json(); rows += part
            if len(part) < 1000:
                break
        return [(x["data"], x.get("updated") or "") for x in rows if not str(x.get("lr_no", "")).startswith("__")]
    with db() as c:
        return [(a, b or "") for a, b in c.execute("select data, updated from lr order by updated desc, id desc")]

def lr_everyone():
    """Sab branch ki LR - sirf number, duplicate aur admin ke kaam ke liye. Screen par hamesha lr_all()."""
    out = []
    for data, upd in _lr_rows():
        d = finish(json.loads(data)); d["_updated"] = upd
        out.append(d)
    return out

def lr_all():
    """Saved LR jo is user ko dikhni chahiye, sabse naya pehle."""
    sc = cur_scope()
    return [d for d in lr_everyone() if sc is None or branch_of(d) == sc]

def sees_all_lr():
    """Admin ne is user ko sabhi branch ki LR dekhne ki chhoot di hai (sirf dekhna / print, badalna nahi)."""
    u = cur_user() or {}
    return bool(u.get("all_lr")) and not u.get("admin") and u.get("branch") != NOBODY

def _norm_no(no):
    return str(no or "").strip().upper()

def lr_exists(no):
    """Kisi bhi branch mein ye number hai?"""
    _lr_rows.clear()
    return _lr_any(no) is not None

def _lr_any(no):
    n = _norm_no(no)
    return next((x for x in lr_everyone() if _norm_no(x["lr_no"]) == n), None) if n else None

@st.cache_data(ttl=60, show_spinner=False)
def lr_numbers():
    """Live duplicate warning ke liye saved LR numbers (1 min cache, save par turant refresh)."""
    try:
        return {_norm_no(x["lr_no"]) for x in lr_everyone()}
    except Exception:
        return set()

def lr_get(no):
    """Ek saved LR (ya None)."""
    n = _norm_no(no)
    try:
        return next((x for x in lr_all() if _norm_no(x["lr_no"]) == n), None)
    except Exception:
        return None


class LRTaken(Exception):
    pass

def lr_save(d, remember=True, new=False):
    """Naya LR jodta hai ya wahi LR number ho to usi ko update karta hai. Doosri branch ki LR koi user nahi badal sakta.
    new=True: number pehle se ho to LRTaken (do branch ek saath wahi number na likh dein)."""
    d = dict(d); old = _lr_any(d.get("lr_no")) or {}; u = cur_user()
    if u and u.get("branch") == NOBODY and not u.get("admin"):
        raise PermissionError("Aapki ID band hai ya password badal gaya hai. Dobara login karein.")
    if u and not u.get("admin"):
        if old and branch_of(old) != my_branch():
            raise PermissionError(f"LR {d.get('lr_no')} doosri branch ki hai, aap use nahi badal sakte.")
        d["branch"] = my_branch()
    else:
        d["branch"] = d.get("branch") or (branch_of(old) if old else my_branch())
        if old and d["branch"] != branch_of(old) and (old.get("billed_in") or len((old.get("bill") or {}).get("lrs") or []) > 1):
            raise RuntimeError("Ye LR kai LR wale bill mein hai, isliye iski branch nahi badal sakti.")
    uid = (u or {}).get("id", "")
    d["by"], d["upd_by"] = old.get("by") or d.get("by") or uid, uid or d.get("upd_by") or ""
    for k in ("bill", "billed_in"):   # LR edit karne par uska bill / bill ka link na mite
        if k not in d and old.get(k):
            d[k] = old[k]
    data = json.dumps(lr_pack(d), ensure_ascii=False)
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1])
        if not new:
            h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + f"/rest/v1/{TABLE}" + ("" if new else "?on_conflict=lr_no"), headers=h, timeout=20,
                          json={"lr_no": d["lr_no"], "data": data, "updated": dt.datetime.now(dt.timezone.utc).isoformat()})
        if new and r.status_code == 409:
            _lr_rows.clear(); raise LRTaken(d["lr_no"])
        _chk(r)
    else:
        now = dt.datetime.now().isoformat()
        with db() as c:
            if new and c.execute("select 1 from lr where lr_no=?", (d["lr_no"],)).fetchone():
                raise LRTaken(d["lr_no"])
            c.execute("insert into lr(lr_no,data,created,updated) values(?,?,?,?) "
                      "on conflict(lr_no) do update set data=excluded.data, updated=excluded.updated", (d["lr_no"], data, now, now))
    _lr_rows.clear()
    if remember:
        remember_parties(d)
    lr_numbers.clear(); party_names.clear(); place_names.clear()

def next_lr_no():
    """Is branch ka agla number. Branch ka apna prefix ho to uski alag ginti."""
    pre = (branches().get(form_branch()) or {}).get("lr_prefix") or cfg("LR_PREFIX")
    try:
        start = int(cfg("LR_START") or 1)
    except ValueError:
        start = 1
    try:
        nums = [int(m.group(1)) for x in lr_everyone() if (m := re.fullmatch(re.escape(pre) + r"(\d+)", x["lr_no"]))]
    except Exception:
        nums = []
    return f"{pre}{max(nums + [start - 1]) + 1}"

# ---------- voice + AI ----------
# ---------- voice + AI ----------
# Model band ho jaaye (404) to agle model par apne aap chala jaata hai
GEM_MODELS = [m for m in [S.get("GEMINI_MODEL"), "gemini-3.5-flash-lite", "gemini-flash-latest"] if m]

@st.cache_resource
def _gem():
    # client ko cache mein sambhal ke rakhte hain, warna request ke beech band ho jaata hai
    from google import genai
    return genai.Client(api_key=S["GEMINI_API_KEY"])

def _gen(**kw):
    last = None
    for m in GEM_MODELS:
        try:
            return _gem().models.generate_content(model=m, **kw)
        except Exception as e:
            last = e
            if "404" in str(e) or "NOT_FOUND" in str(e):
                continue
            raise
    raise last

def transcribe(audio_bytes, mime="audio/wav", name="voice.wav"):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gen(contents=[
            "Transcribe this Hindi/Gujarati/Hinglish/Marathi transport LR dictation exactly. "
            "Write names in English letters, numbers as digits. Return only the text.",
            types.Part.from_bytes(data=audio_bytes, mime_type=mime)])
        return r.text.strip()
    from openai import OpenAI
    cl = OpenAI(api_key=S["OPENAI_API_KEY"])
    r = cl.audio.transcriptions.create(
        model="whisper-1", file=(name, audio_bytes), language="hi",
        prompt="Parcel booking LR: sender, receiver, source city, destination city, carton, box, mobile, "
               "weight kg, freight, TBB, To Pay, Paid, truck number, advance")
    return r.text

PROMPT = """Extract parcel booking / transport LR fields from the spoken text (Hindi/Gujarati/Hinglish/Marathi/English).
Return ONLY a JSON object with these keys; use "" if not said, never guess:
lr_no, date (YYYY-MM-DD or ""), frm (source city), to (destination city), mode ("BY ROAD","BY TRAIN","BY AIR","BY SEA" or ""),
truck (vehicle number, uppercase, no spaces, e.g. GJ06AB1234), driver (driver name), driver_mob,
sender, sender_mobile, sender_mobile2, sender_address, sender_city, sender_state, sender_gst (consignor / bhejne wala),
receiver, receiver_mobile, receiver_mobile2, receiver_address, receiver_city, receiver_state, receiver_gst (consignee / lene wala),
bill_to ("Sender" or "Receiver" if the bill is in the name of the sender or the receiver, otherwise the third party's name),
bill_to_mobile, bill_to_address, bill_to_city, bill_to_state, bill_to_gst,
docs (LIST, one entry per invoice; each: inv (invoice number), items (goods as on the invoice), value (rupees number), eway (e-way bill number)),
items (LIST, one entry per different goods; each: packages (number of units/parcels), packing (item type, e.g. Box, Carton, Bori, Drum), descr (goods name);
example: "2 carton copper rod aur 5 bori chawal" gives two entries),
weight (number exactly as said, do NOT convert), wunit ("KG", "MT" for ton/tonne, "Fixed", or ""),
charges in rupees, numbers only: freight (bhada), pickup, pickup_hamali, off_hamali, delivery, delivery_hamali, bilty, doc, eway_charge, pod, fuel, other,
ftype (one of "To Pay", "Paid", "TBB", or ""), advance (rupees number), txn (UPI / bank transaction id), booked_by, remark.
Write names, cities and addresses in English letters. Text: """

def extract(text):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gen(contents=PROMPT + text,
            config=types.GenerateContentConfig(response_mime_type="application/json"))
        raw = r.text
    else:
        import anthropic
        cl = anthropic.Anthropic(api_key=S["ANTHROPIC_API_KEY"])
        m = cl.messages.create(model=S.get("CLAUDE_MODEL", "claude-haiku-5-5"), max_tokens=2000,
                               messages=[{"role": "user", "content": PROMPT + text}])
        raw = m.content[0].text
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    return json.loads(raw)

# ---------- Party ki yaad (ek baar daala to mobile, address, GSTIN yaad rehta hai) ----------
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")

def _pkey(name):
    return re.sub(r"\s+", " ", str(name or "")).strip().upper()


def party_rec(name):
    return bill_parties().get(_pkey(name)) or {}

def remember_parties(d):
    """LR save hone par Sender / Receiver / Bill To ke bhare hue khane party list mein yaad rakho."""
    try:
        code = branch_of(d); p = parties_of(code, True); changed = False
        for w in WHO:
            nm = str(d.get(w, "") or "").strip()
            if not nm:
                continue
            old = p.get(_pkey(nm), {"name": nm, "tax": "NONE"}); rec = dict(old)
            for f, k in (("mob", "mob"), ("mob2", "mob2"), ("addr", "addr"), ("city", "city"), ("state", "state"), ("gst", "gstin")):
                v = str(d.get(f"{w}_{f}", "") or "").strip()
                if v:
                    rec[k] = v
            if rec != old or _pkey(nm) not in p:
                p[_pkey(nm)] = rec; changed = True
        if changed:
            parties_put(code, p)
    except Exception:
        pass   # yaad na rahe to bhi LR save ho jaana chahiye

def _party_cb(who):
    """Party ka naam badla: saved details bhar do; pichhli party ki apne aap bhari details hata do."""
    ss = st.session_state
    rec = party_rec(ss.get("f_" + who))
    prev = ss.get("_auto_" + who) or {}
    now = {}
    for f, k in (("mob", "mob"), ("mob2", "mob2"), ("addr", "addr"), ("city", "city"), ("state", "state"), ("gst", "gstin")):
        key = f"f_{who}_{f}"; v = str(rec.get(k, "") or "")
        if v:
            ss[key] = v; now[f] = v
        elif prev.get(f) and ss.get(key) == prev[f]:
            ss[key] = ""
    ss["_auto_" + who] = now
    place = {"consignor": "f_frm", "consignee": "f_to"}.get(who)
    if place and rec.get("city") and not str(ss.get(place, "")).strip():
        ss[place] = rec["city"]

@st.cache_data(ttl=60, show_spinner=False)
def _party_names(scope):
    """Dropdown ke liye saved Consignor/Consignee naam: Parties list + purane LR + laptop ki list."""
    seen = {}
    def add(n):
        n = re.sub(r"\s+", " ", str(n or "")).strip()
        if n and _pkey(n) not in seen:
            seen[_pkey(n)] = n
    try:
        for v in bill_parties().values():
            add(v.get("name"))
    except Exception:
        pass
    try:
        for x in lr_all():
            add(x.get("consignor")); add(x.get("consignee"))
    except Exception:
        pass
    return sorted(seen.values(), key=str.upper)

@st.cache_data(ttl=60, show_spinner=False)
def _place_names(scope):
    """From / To dropdown ke liye purane LR ki jagah ke naam."""
    seen = {}
    try:
        for x in lr_all():
            for n in (x.get("frm"), x.get("to")):
                n = re.sub(r"\s+", " ", str(n or "")).strip()
                if n and _pkey(n) not in seen:
                    seen[_pkey(n)] = n
    except Exception:
        pass
    return sorted(seen.values(), key=str.upper)

def party_names():
    return _party_names(cur_scope())

def place_names():
    return _place_names(cur_scope())
party_names.clear, place_names.clear = _party_names.clear, _place_names.clear

def _place_pick_cb(k):
    ss = st.session_state
    if ss.get("pick_" + k):
        ss["f_" + k] = ss["pick_" + k]


def _party_pick_cb(who):
    ss = st.session_state
    if ss.get("pick_" + who):
        ss["f_" + who] = ss["pick_" + who]
        _party_cb(who)

def match_party(name):
    low = {x.lower(): x for x in party_names()}
    m = difflib.get_close_matches(str(name or "").lower(), list(low), n=1, cutoff=0.9)
    return low[m[0]] if m else name

def _gst_cb(who):
    ss = st.session_state; k = f"f_{who}_gst"
    ss[k] = re.sub(r"\s+", "", str(ss.get(k, ""))).upper()
    code = state_of(ss[k])[0]
    if code in GST_STATES:
        ss[f"f_{who}_state"] = code

def tnorm(x):
    """Truck number ek jaisa: 'gj-06 ab 1234' -> 'GJ06AB1234'."""
    return re.sub(r"[^A-Z0-9]", "", str(x or "").upper())

def _truck_cb(k="f_truck"):
    st.session_state[k] = tnorm(st.session_state.get(k))

# ---------- LR copies: 1 ya saari ----------
def lr_all_copies():
    return [x.strip().upper() for x in str(cfg("LR_COPIES", "CONSIGNEE COPY,CONSIGNOR COPY,DRIVER COPY,TRANSPORTER COPY")).split(",") if x.strip()]

def lr_copy_mode():
    m = st.session_state.get("lr_ncopy") or cfg("LR_COPY_MODE", "all")
    return "1" if str(m) == "1" else "all"

def lr_copy_list():
    allc = lr_all_copies()
    return [""] if lr_copy_mode() == "1" or not allc else allc


def _ncopy_cb(wkey):
    v = st.session_state.get(wkey, "all")
    st.session_state["lr_ncopy"] = v
    try:
        cfg_save({"LR_COPY_MODE": v})
    except Exception:
        pass

def copy_choice(wkey):
    """LR PDF ki copies chunne ka option (Naya LR aur Saved LR dono jagah, ek hi choice)."""
    n = len(lr_all_copies()) or 1
    st.session_state[wkey] = lr_copy_mode()
    st.radio("LR PDF mein kitni copies?", ["1", "all"], key=wkey, horizontal=True, on_change=_ncopy_cb, args=(wkey,),
             format_func=lambda v: "1 copy" if v == "1" else f"{n} copies ({', '.join(x.title() for x in lr_all_copies())})")


# ---------- form state ----------
IT = (("ipack", "packing"), ("idesc", "descr"), ("ipk", "packages"))
DC = (("dinv", "inv"), ("ditm", "items"), ("dval", "value"), ("dewb", "eway"))

def _blank_form():
    ss = st.session_state
    keep = ss.get("f_booked_by", "")
    for k in KEYS:
        ss["f_" + k] = ""
    ss["f_booked_by"] = keep
    ss["n_items"] = ss["n_docs"] = 1
    for i in range(MAXI):
        for p, _ in IT:
            ss[f"f_{p}_{i}"] = ""
    for i in range(MAXD):
        for p, _ in DC:
            ss[f"f_{p}_{i}"] = ""
    ss["f_ftype"], ss["f_mode"], ss["f_kind"], ss["f_runit"] = "To Pay", "BY ROAD", "Sender", "KG"
    ss["f_date"], ss["f_load_date"], ss["f_sign"] = dt.date.today(), None, True
    ss["f_branch"] = ss.get("adm_branch") or HO     # sirf admin ke form mein dikhta hai
    for w in WHO:
        ss["_auto_" + w] = {}

def init():
    ss = st.session_state
    if "f_lr_no" not in ss:
        _blank_form()
    else:   # doosre page par jaane par Streamlit widget ki value hata deta hai - yahan bachate hain
        for k in list(ss.keys()):
            if str(k).startswith("f_"):
                ss[k] = ss[k]
    if ss.get("_lr_no_next"):
        ss["f_lr_no"] = ss["_auto_no"] = ss.pop("_lr_no_next")
    if ss.get("f_branch") not in branches():
        ss["f_branch"] = HO
    # khaali ho, ya apne aap diya number is beech doosri branch le chuki ho: agla number
    if not ss["f_lr_no"] or (not ss.get("edit_lr") and ss["f_lr_no"] == ss.get("_auto_no") and _norm_no(ss["f_lr_no"]) in lr_numbers()):
        ss["f_lr_no"] = ss["_auto_no"] = next_lr_no()

def _state_code(name):
    t = re.sub(r"[^a-z]", "", str(name or "").lower())
    return next((c for c, n in GST_STATES.items() if t and re.sub(r"[^a-z]", "", n.lower()).startswith(t)), "")

def apply(d):
    """Sirf wahi khane bharta hai jo bole gaye; baaki jaise hain waise rehte hain."""
    ss = st.session_state; filled = []
    g = lambda k: str(d.get(k, "") or "").strip()
    def put(k, v, lab):
        if v:
            ss["f_" + k] = v
            if lab not in filled:
                filled.append(lab)
    put("lr_no", g("lr_no"), "RGP No"); put("frm", g("frm"), "Source city"); put("to", g("to"), "Destination city")
    put("truck", tnorm(g("truck")), "Truck"); put("driver", g("driver"), "Driver"); put("driver_mob", g("driver_mob"), "Driver")
    if g("mode").upper() in MODES[:4]:
        ss["f_mode"] = g("mode").upper()
    bt = g("bill_to")
    if bt.lower() in ("sender", "receiver", "consignor", "consignee"):
        ss["f_kind"] = "Sender" if bt.lower() in ("sender", "consignor") else "Receiver"; filled.append("Bill To")
        bt = ""
    elif bt:
        ss["f_kind"] = "Other"
    for w, src, nm in (("consignor", "sender", g("sender")), ("consignee", "receiver", g("receiver")), ("billto", "bill_to", bt)):
        if nm:
            put(w, match_party(nm), WHO_LABEL[w]); _party_cb(w)
        if w == "billto" and ss["f_kind"] != "Other":
            continue
        for f, s in (("mob", "mobile"), ("mob2", "mobile2"), ("addr", "address"), ("city", "city")):
            put(f"{w}_{f}", g(f"{src}_{s}"), WHO_LABEL[w] + " details")
        put(f"{w}_state", _state_code(g(src + "_state")), WHO_LABEL[w] + " details")
        if g(src + "_gst"):
            put(f"{w}_gst", g(src + "_gst"), WHO_LABEL[w] + " details"); _gst_cb(w)
    for key, spec, mx, cnt, lab in (("items", IT, MAXI, "n_items", "Goods"), ("docs", DC, MAXD, "n_docs", "Documents")):
        ls = [x for x in (d.get(key) if isinstance(d.get(key), list) else []) if isinstance(x, dict) and any(str(x.get(k) or "").strip() for _, k in spec)][:mx]
        if ls:
            ss[cnt] = len(ls)
            for i in range(mx):
                for p, k in spec:
                    ss[f"f_{p}_{i}"] = str((ls[i] if i < len(ls) else {}).get(k) or "").strip()
            filled.append(f"{lab} ({len(ls)})")
    if g("weight") or g("wunit"):
        put("weight", parse_wt(f"{g('weight')} {g('wunit')}")[0], "Weight")
    for k, _ in CHARGES:
        src = {"freight": "freight", "c_eway": "eway_charge"}.get(k, k[2:])
        put(k, g(src), "Charges")
    if g("ftype") in PAY:
        ss["f_ftype"] = g("ftype"); filled.append("Payment type")
    for k, lab in (("advance", "Advance"), ("txn", "Txn ID"), ("booked_by", "Booked by"), ("remark", "Remark")):
        put(k, g(k), lab)
    try:
        if g("date"):
            ss["f_date"] = dt.date.fromisoformat(g("date"))
    except ValueError:
        pass
    return filled

def num(x):
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?|-?\.\d+", str(x if x is not None else ""))
    return float(m.group(0).replace(",", "")) if m else 0.0

def _rows(prefixes, n):
    ss = st.session_state; out = []
    for i in range(n):
        it = {k: re.sub(r"\s+", " ", str(ss.get(f"f_{p}_{i}", "") or "")).strip() for p, k in prefixes}
        if any(it.values()):
            out.append(it)
    return out

def parse_wt(text):
    """Actual Wt box ka text ('2 MT', '500 kg', '2.5 ton', 'Fixed', '5 MT fixed') ->
    (chhapne wala text, unit 'KG'/'MT'/'Fixed'). Unit na likha ho to KG."""
    t = str(text or "").strip()
    if not t:
        return "", "KG"
    low = t.lower()
    m = re.search(r"\d[\d,]*(?:\.\d+)?", t)
    n = m.group(0).replace(",", "") if m else ""
    fixed = "fix" in low
    low = re.sub(r"fix(ed)?", " ", low)   # '3mtfixed' jaisa likha ho to bhi MT pakde
    # number se chipka unit bhi chalega: 3MT, 3mt, 2.5ton, 500kg
    if re.search(r"(?<![a-z])(mt|m\.\s*t\.?|tons?|tonnes?|tn)(?![a-z])|टन", low):
        base = "MT"
    elif re.search(r"(kg|kgs|kilo|किलो)", low):
        base = "KG"
    else:
        base = "KG" if n else ""
    if fixed:
        return (f"{n} {base} FIXED".replace("  ", " ") if n else "FIXED"), "Fixed"
    return (f"{n} {base}" if n else t), (base or "KG")


def wtxt(d):
    """'500 KG', '2 MT' ya 'FIXED'."""
    v = str(d.get("weight", "") or "").strip()
    return v or ("FIXED" if d.get("wunit") == "Fixed" else "")

def weight_kg(d):
    """Jodne ke liye KG mein; pata na ho to None."""
    v, u = parse_wt(d.get("weight"))
    m = re.search(r"\d[\d.]*", v)
    if not m:
        return None
    return float(m.group(0)) * (1000 if " MT" in " " + v.upper() else 1)

def items_summary(items):
    """DB / list / WhatsApp ke liye chhota saar."""
    pk = [it["packages"] for it in items if it["packages"]]
    try:
        total = f"{sum(float(x) for x in pk):g}" if pk else ""
    except ValueError:
        total = " + ".join(pk)
    packing = ", ".join(dict.fromkeys(it["packing"] for it in items if it["packing"]))
    descr = "; ".join(it["descr"] for it in items if it["descr"])
    return total, packing, descr

# ---------- hisaab ----------
def lr_total(d):
    return round(sum(num(d.get(k)) for k, _ in CHARGES), 2)

def lr_received(d):
    """Mila hua paisa: advance; 'Paid' LR mein advance khaali ho to poora mila hua."""
    a = num(d.get("advance"))
    return a if a else (lr_total(d) if d.get("ftype") == "Paid" else 0.0)

def lr_balance(d):
    return round(lr_total(d) - lr_received(d), 2)

def money(x, zero=""):
    v = round(float(x or 0), 2)
    if not v:
        return zero
    t = inr(v)
    return t[:-3] if t.endswith(".00") else t

def dmy(x):
    try:
        return dt.date.fromisoformat(str(x)).strftime("%d-%m-%Y")
    except ValueError:
        return str(x or "")

# ---------- fonts ----------
@st.cache_resource
def _fonts():
    F = os.path.join(HERE, "fonts")
    for n, f in (("Cal-B", "Carlito-Bold.ttf"), ("Ari", "LiberationSans-Regular.ttf"), ("Ari-B", "LiberationSans-Bold.ttf"),
                 ("Guj", "NotoSansGujarati_700Bold.ttf"), ("Dev", "NotoSansDevanagari_700Bold.ttf")):
        p = os.path.join(F, f)
        if not os.path.exists(p):   # GitHub par fonts folder ke bahar upload ho gaye hon to
            p = os.path.join(HERE, f)
        pdfmetrics.registerFont(TTFont(n, p))
    return True
_fonts()

def indic(s):
    """Gujarati / Hindi mein likha ho to uska font, warna None."""
    s = str(s or "")
    return "Guj" if re.search(r"[\u0A80-\u0AFF]", s) else "Dev" if re.search(r"[\u0900-\u097F]", s) else None

def esc(s):
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def draw_text(c, x, y, s, sz, font, al="l", maxw=None, rgb=(0, 0, 0), minsz=4):
    """Ek line likhta hai (jagah kam ho to chhota karke). y = baseline (PDF ka, neeche se)."""
    s = str(s or "")
    if not s:
        return
    f = indic(s)
    if f:   # Gujarati/Hindi: jude akshar sahi banne ke liye Paragraph (shaping) se
        from reportlab.lib.colors import Color
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.platypus import Paragraph
        w = maxw or 560; sz *= 0.88
        while True:
            p = Paragraph(esc(s), ParagraphStyle("i", fontName=f, fontSize=sz, leading=sz * 1.25, alignment={"l": 0, "c": 1, "r": 2}[al], textColor=Color(*rgb), shaping=1))
            _, h = p.wrap(w, 1000)
            if h <= sz * 1.3 or sz <= minsz:
                break
            sz -= 0.5
        p.drawOn(c, {"l": x, "c": x - w / 2, "r": x - w}[al], y - sz * 0.25 - (h - sz * 1.25))
        return
    while maxw and stringWidth(s, font, sz) > maxw and sz > minsz:
        sz -= 0.25
    c.setFillColorRGB(*rgb); c.setFont(font, sz)
    {"l": c.drawString, "c": c.drawCentredString, "r": c.drawRightString}[al](x, y, s)

# ---------- QR code ----------
def lr_qr_text(d):
    """Laptop (offline) par: QR mein LR ki zaroori details."""
    rows = [("RGP", d["lr_no"]), ("Dt", dmy(d["date"])), ("", f"{d['frm']} > {d['to']}"), ("S", str(d["consignor"])[:28]),
            ("R", str(d["consignee"])[:28]), ("Units", d.get("packages", "")), ("Truck", d["truck"]),
            (d["ftype"], money(lr_total(d)))]
    return "\n".join((f"{k}: {v}" if k else v) for k, v in rows if v)

def _qr_secret():
    return (str(S.get("QR_SECRET") or "") or str(S.get("SUPABASE_KEY") or "") or "rapid-group-lr").encode()

def _clean(x):
    return str(x or "").replace("\x1f", " ").replace("\x1e", " ").replace("\x1d", " ")

def _no_sig(no):
    return base64.urlsafe_b64encode(hmac.new(_qr_secret() + b"/lr", _norm_no(no).encode(), hashlib.sha256).digest()[:9]).decode()

def app_url():
    b = str(cfg("APP_URL")).strip().rstrip("/")
    return b if not b or b.startswith("http") else "https://" + b

def lr_qr_payload(d):
    """Online (Supabase + app ka link) ho to LR kholne ka chhota signed link, warna details ka text."""
    if app_url() and _sb():
        return f"{app_url()}/?n={quote(str(d['lr_no']).strip())}&s={_no_sig(d['lr_no'])}"
    return lr_qr_text(d)

def pdf_name(d):
    """PDF ki file ka naam = Consignor + LR number + date (search karna aasaan)."""
    import unicodedata
    def clean(x, n):
        t = "".join(ch if (unicodedata.category(ch)[0] in "LMN" or ch in " .-_") else " " for ch in str(x or ""))
        return re.sub(r"\s+", " ", t).strip(" .")[:n]
    try:
        ds = dt.date.fromisoformat(str(d.get("date"))).strftime("%d-%m-%Y")
    except Exception:
        ds = ""
    return " ".join(x for x in (clean(d.get("consignor"), 50), clean(d.get("lr_no"), 20), ds) if x) + ".pdf"

def fit_a4(pdf_bytes, landscape=True, margin=18):
    """Har page ko A4 par (printer ke kinare chhod kar) poora fit karo - koi column na kate."""
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            return pdf_bytes
    src = fitz.open(stream=pdf_bytes, filetype="pdf")
    out = fitz.open()
    W, H = (842, 595) if landscape else (595, 842)
    for i in range(len(src)):
        r = src[i].rect
        sc = min((W - 2 * margin) / r.width, (H - 2 * margin) / r.height)
        w, h = r.width * sc, r.height * sc
        x0, y0 = (W - w) / 2, margin if not landscape else (H - h) / 2
        pg = out.new_page(width=W, height=H)
        pg.show_pdf_page(fitz.Rect(x0, y0, x0 + w, y0 + h), src, i)
    out.set_metadata(src.metadata or {})
    return out.tobytes(garbage=3, deflate=True)

def _auto_dl(data, fname, mime="application/pdf"):
    """Save ke baad PDF apne aap download (browser mein)."""
    import streamlit.components.v1 as components, time as _t
    b64 = base64.b64encode(data).decode()
    components.html(f"""<!-- {_t.time()} --><script>
(function(){{ const s = atob("{b64}"); const a = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) a[i] = s.charCodeAt(i);
let W = window; try {{ if (window.parent && window.parent.document) W = window.parent; }} catch (e) {{}}
const l = W.document.createElement("a"); l.href = W.URL.createObjectURL(new W.Blob([a], {{type: "{mime}"}})); l.download = {json.dumps(fname)};
l.style.display = "none"; W.document.body.appendChild(l); l.click(); setTimeout(() => l.remove(), 2000); }})();
</script>""", height=0)

def _defer_cb(key):
    """Button ka kaam agle run mein (taaza details ke saath) - taaki aakhri bhara box bhi save/PDF mein aaye."""
    st.session_state["_defer"] = key

def _run_defer(key, cb, args=(), dl=None):
    ss = st.session_state
    if dl is not None and ss.get("_autodl") == key:
        ss.pop("_autodl", None)
        _auto_dl(dl[0], dl[1])
        st.download_button("⬇️ PDF download na hui ho to yahan dabayein", dl[0], file_name=dl[1], mime="application/pdf",
                           use_container_width=True, key="again_" + key)
    if ss.get("_defer") != key:
        return
    ss.pop("_defer", None)
    for m in ("msg2", "bmsg"):
        ss.pop(m, None)
    _before = {k: ss[k] for k in list(ss.keys()) if str(k).startswith(("msg", "bmsg"))}
    g = globals()
    _ob = g.get("open_bill_cb")
    if _ob:   # bill page kholna agle run ki shuruaat mein (menu ban chuka hai)
        g["open_bill_cb"] = lambda no, *a, **k: ss.__setitem__("_open_bill_next", no)
    try:
        r = cb(*args)
    finally:
        if _ob:
            g["open_bill_cb"] = _ob
    ok = r is True or (r is None and any(str(k).startswith(("msg", "bmsg")) and isinstance(v, (tuple, list)) and v and v[0] == "success"
                                         and _before.get(k) is not v for k, v in ss.items()))
    if dl is not None and ok:
        ss["_autodl"] = key
    st.rerun()

def print_button(pdf_bytes, label="🖨️ Print", key="p", auto=False):
    """Button dabate hi browser ka Print dialog khulta hai (PDF chhupi frame mein load hoti hai).
    Mobile par PDF naye tab mein khulti hai, wahan se Share > Print karein."""
    import streamlit.components.v1 as components
    b64 = base64.b64encode(pdf_bytes).decode()
    components.html(f"""
<style>
 body{{margin:0;font-family:"Source Sans Pro",sans-serif}}
 button{{width:100%;height:40px;border-radius:8px;border:1px solid rgba(49,51,63,.25);background:#fff;
   font-size:15px;cursor:pointer;color:#31333F}}
 button:hover{{border-color:#ff4b4b;color:#ff4b4b}}
</style>
<button id="b">{label}</button>
<script>
const b64 = "{b64}";
function blobUrl(){{
  const bin = atob(b64); const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return URL.createObjectURL(new Blob([arr], {{type: "application/pdf"}}));
}}
document.getElementById("b").onclick = function(){{
  const url = blobUrl();
  if (/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)) {{ window.open(url, "_blank"); return; }}
  let f = document.getElementById("pf");
  if (f) f.remove();
  f = document.createElement("iframe");
  f.id = "pf"; f.style.position = "fixed"; f.style.width = "1px"; f.style.height = "1px";
  f.style.border = "0"; f.style.opacity = "0"; f.src = url;
  f.onload = function(){{
    setTimeout(function(){{
      try {{ f.contentWindow.focus(); f.contentWindow.print(); }}
      catch (e) {{ window.open(url, "_blank"); }}
    }}, 300);
  }};
  document.body.appendChild(f);
}};
if ({'true' if auto else 'false'} && !/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)) {{ document.getElementById("b").click(); }}
</script>""", height=44)

def pdf_to_png(pdf_bytes):
    try:
        try:
            import pymupdf as fz
        except ImportError:
            import fitz as fz
        doc = fz.open(stream=pdf_bytes, filetype="pdf")
        return doc[0].get_pixmap(dpi=140).tobytes("png")
    except Exception:
        return None

def _qr(text):
    """QR banata hai reportlab ke apne encoder se (koi extra library nahi chahiye)."""
    from reportlab.graphics.barcode import qrencoder
    q = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.L)
    q.addData(text)
    q.make()
    return q

def qr_matrix(text):
    q = _qr(text)
    n = q.getModuleCount()
    return [[bool(q.isDark(r, c)) for c in range(n)] for r in range(n)]

def qr_png(text, box=12, border=4):
    from PIL import Image
    m = qr_matrix(text)
    n = len(m)
    im = Image.new("1", ((n + 2 * border) * box,) * 2, 1)
    px = im.load()
    for r, row in enumerate(m):
        for c, v in enumerate(row):
            if v:
                for y in range((r + border) * box, (r + border + 1) * box):
                    for x in range((c + border) * box, (c + border + 1) * box):
                        px[x, y] = 0
    buf = io.BytesIO()
    im.convert("L").save(buf, "PNG")
    return buf.getvalue()


# ---------- LR PDF: Rapid Group ka Parcel Booking format ----------
XS = (9.0, 78.2, 178.3, 242.5, 317.4, 389.4, 452.8, 519.1, 589.7)   # asli copy ke khadi lakeeron ki jagah
RH = 14.41                                                          # ek line ki oonchai

def make_pdf(d):
    import pymupdf
    d = finish(dict(d))
    nd, ng = max(1, len(d["docs"])), max(2, len(d["items"]))
    shift = RH * ((nd - 1) + (ng - 2))
    H = 853 + shift
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(595.92, H))
    c.setTitle(f"RGP {d['lr_no']}"); c.setAuthor(cfg("COMPANY_NAME"))
    B, A, AB, TB = "Cal-B", "Ari", "Ari-B", "Times-Bold"
    LG, GR, BK, WH = (0.937,) * 3, (0.682, 0.667, 0.667), (0, 0, 0), (1, 1, 1)
    x0, x1, x2, x3, x4, x5, x6, x7, x8 = XS
    def T(x, y, s, sz=10.56, f=B, al="l", maxw=None, rgb=BK, minsz=4):
        draw_text(c, x, H - y, s, sz, f, al, maxw, rgb, minsz)
    def box(xa, ya, xb, yb, fill=None):
        c.setLineWidth(0.72); c.setStrokeColorRGB(*BK)
        if fill:
            c.setFillColorRGB(*fill)
        c.rect(xa, H - yb, xb - xa, yb - ya, stroke=1, fill=1 if fill else 0)
    def cell(xa, xb, y, s, al="l", sz=10):
        """Ek khane mein value; bahut lambi ho to 2 chhoti line."""
        s = re.sub(r"\s+", " ", str(s or "")).strip(); w = xb - xa - 5
        if not s:
            return
        if not indic(s) and stringWidth(s, B, 7.5) > w:
            z = 6.6
            while z > 4 and len(simpleSplit(s, B, z, w)) > 2:
                z -= 0.25
            for i, ln in enumerate(simpleSplit(s, B, z, w)[:2]):
                T(xa + 2.5, y + 6.2 + i * 6.4, ln, z)
            return
        T({"l": xa + 2.5, "c": (xa + xb) / 2, "r": xb - 3}[al], y + 11.2, s, sz, al=al, maxw=w)
    def row(y, xs, n=1):
        for a, b in zip(xs, xs[1:]):
            box(a, y, b, y + RH * n)
    def lab(xa, xb, y, s, al="l", sz=10.56):
        T(xa + 2.5 if al == "l" else (xa + xb) / 2, y + 11.2, s, sz, al=al, maxw=xb - xa - 2)
    def band(y, s, dark=False, xa=x0, xb=x8):
        box(xa, y, xb, y + RH, BK if dark else GR)
        T((xa + xb) / 2, y + 11.2, s, al="c", maxw=xb - xa - 8, rgb=WH if dark else BK)

    mobs = ", ".join(m.strip() for m in cfg("MOBILES").split(",") if m.strip())
    try:
        mat = qr_matrix(lr_qr_payload(d))
    except Exception:
        mat = None
    for COPY in lr_copy_list():
        # ---- header ----
        for a, b in ((x0, x1), (x1, x2), (x2, x4), (x4, x6), (x6, x8)):
            box(a, 6.8, b, 33.5, LG)
        for a, b, k, v in ((x0, x1, "PAN NO:", cfg("PAN")), (x1, x2, "GST NO:", cfg("GSTIN"))):
            T((a + b) / 2, 17.3, k, f=TB, al="c"); T((a + b) / 2, 30.3, v, f=TB, al="c", maxw=b - a - 3)
        T((x2 + x4) / 2, 23.8, cfg("ISO"), al="c", maxw=132)
        T((x4 + x6) / 2, 23.8, "IEC: " + cfg("IEC") if cfg("IEC") else "", al="c", maxw=130)
        T((x6 + x8) / 2, 23.8, cfg("UDYAM"), al="c", maxw=132)
        box(x0, 33.5, x1, 74.6); box(x1, 33.5, x4, 74.6, LG)
        if os.path.exists(LOGO):
            c.drawImage(ImageReader(LOGO), x0 + 1, H - 74.1, x1 - x0 - 2, 40.2, preserveAspectRatio=True, anchor="c", mask="auto")
        T((x1 + x4) / 2, 62, cfg("COMPANY_NAME"), 22.1, TB, "c", maxw=x4 - x1 - 10)
        box(x4, 33.5, x8, 47.9, LG); box(x4, 47.9, x8, 74.6, LG)
        T((x4 + x8) / 2, 44.7, mobs, f=AB, al="c", maxw=x8 - x4 - 6)
        T((x4 + x8) / 2, 58.4, "Email ID : " + cfg("EMAIL"), f=AB, al="c", maxw=x8 - x4 - 6)
        web = cfg("WEBSITE")
        if web:
            ww = stringWidth(web, AB, 10.56); xs_ = (x4 + x8) / 2 - (ww + 24) / 2
            gx, gy = xs_ + 5.5, H - 67.8   # duniya (globe) ka nishaan
            c.setFillColorRGB(0.12, 0.65, 0.80); c.setStrokeColorRGB(0.02, 0.35, 0.50); c.setLineWidth(0.7); c.circle(gx, gy, 5.3, fill=1)
            c.setLineWidth(0.4); c.ellipse(gx - 2.4, gy - 5.3, gx + 2.4, gy + 5.3); c.line(gx - 5.3, gy, gx + 5.3, gy); c.line(gx, gy - 5.3, gx, gy + 5.3)
            for k in (2.7, -2.7):
                c.line(gx - 4.5, gy + k, gx + 4.5, gy + k)
            T(xs_ + 15, 71.3, ":", f=AB); T(xs_ + 24, 71.3, web, f=AB)
            c.setStrokeColorRGB(*BK); c.setLineWidth(0.72); c.line(xs_ + 24, H - 72.5, xs_ + 24 + ww, H - 72.5)
        y = 74.6
        for s, f in (("REGD. OFFICE: " + cfg("COMPANY_ADDRESS"), A), (cfg("ADDRESS2"), AB), ("BRANCH OFFICE: " + cfg("BRANCH") if cfg("BRANCH") else "", AB)):
            box(x0, y, x8, y + RH); T((x0 + x8) / 2, y + 11.1, s, f=f, al="c", maxw=x8 - x0 - 8); y += RH
        # ---- parcel booking ----
        band(y, "PARCEL BOOKING", True); y += RH
        four = (x0, x2, x4, x6, x8)
        row(y, four); row(y + RH, four)
        for a, b, k, v in zip(four, four[1:], ("RGP NO", "BOOKING DATE", "SOURCE CITY", "DESTINATION CITY"), (d["lr_no"], dmy(d["date"]), d["frm"], d["to"])):
            lab(a, b, y, k, "c"); cell(a, b, y + RH, v, "c", 14 if k == "TOTAL AMOUNT" else 10.56)   # Total bada
        y += 2 * RH
        mt = "MODE OF TRANSPORT" + (f" :  {d['mode']}" if d["mode"] else "") + (f"          TRUCK NO :  {d['truck']}" if d["truck"] else "")
        band(y, mt, True); y += RH
        st_ = lambda w: GST_STATES.get(d.get(w + "_state") or "", "")
        for k1, v1, k2, v2 in (("BILL TO", d["billto"], "MOBILE NO", " / ".join(x for x in (d["billto_mob"], d["billto_mob2"]) if x)),
                               ("ADDRESS", d["billto_addr"], "GST NO", d["billto_gst"]), ("CITY", d["billto_city"], "STATE", st_("billto"))):
            row(y, (x0, x1, x4, x5, x8)); lab(x0, x1, y, k1); lab(x4, x5, y, k2); cell(x1, x4, y, v1); cell(x5, x8, y, v2); y += RH
        band(y, "SENDER", xb=x4); band(y, "RECEIVER", xa=x4); y += RH
        for k, f in (("NAME", ""), ("MOBILE NO", "mob"), ("ADDRESS", "_addr"), ("CITY", "_city"), ("STATE", "_state"), ("GST NO", "_gst")):
            if f == "mob":
                row(y, XS)
                for (a, b, e_, g_, h_), w in (((x0, x1, x2, x3, x4), "consignor"), ((x4, x5, x6, x7, x8), "consignee")):
                    lab(a, b, y, k); cell(b, e_, y, d[w + "_mob"]); lab(e_, g_, y, k); cell(g_, h_, y, d[w + "_mob2"])
            else:
                row(y, (x0, x1, x4, x5, x8))
                for a, b, e_, w in ((x0, x1, x4, "consignor"), (x4, x5, x8, "consignee")):
                    lab(a, b, y, k); cell(b, e_, y, st_(w) if f == "_state" else d[w + f])
            y += RH
        # ---- documents ----
        band(y, "DOCUMENTS"); y += RH
        dx = (x0, x1, x5, x6, x8)
        row(y, dx)
        for a, b, k in zip(dx, dx[1:], ("INVOICE NO", "ITEMS", "VALUE", "EWAY BILL NO")):
            lab(a, b, y, k, "c")
        y += RH
        for i in range(nd):
            r = d["docs"][i] if i < len(d["docs"]) else {}
            row(y, dx)
            v = r.get("value", ""); v = money(num(v)) if re.fullmatch(r"[\d,.\s]+", v or "") else v
            for a, b, t in zip(dx, dx[1:], (r.get("inv"), r.get("items"), v, r.get("eway"))):
                cell(a, b, y, t, "c")
            y += RH
        # ---- goods ----
        band(y, "GOODS DECLARATION"); y += RH
        gx_ = (x0, x1, x7, x8)
        row(y, gx_)
        for a, b, k in zip(gx_, gx_[1:], ("ITEM TYPE", "DESCRIPTION (SAID TO CONTAIN)", "TOTAL UNITS")):
            lab(a, b, y, k, "c")
        y += RH
        for i in range(ng):
            r = d["items"][i] if i < len(d["items"]) else {}
            row(y, gx_); cell(x0, x1, y, r.get("packing"), "c"); cell(x1, x7, y, r.get("descr")); cell(x7, x8, y, r.get("packages"), "c"); y += RH
        # ---- charges ----
        band(y, "CHARGES"); y += RH
        row(y, XS); row(y + RH, XS); row(y + 2 * RH, XS)
        for i, (k, t) in enumerate(CHARGES[:8]):
            T(XS[i] + 2.5, y + 11.9, t, 8.65, maxw=XS[i + 1] - XS[i] - 3); cell(XS[i], XS[i + 1], y + RH, money(num(d[k])), "c")
        for i, (k, t) in enumerate(CHARGES[8:]):
            T(XS[2 * i] + 2.5, y + 2 * RH + 11.9, t, 8.65, maxw=XS[2 * i + 1] - XS[2 * i] - 3); cell(XS[2 * i + 1], XS[2 * i + 2], y + 2 * RH, money(num(d[k])), "c")
        y += 3 * RH
        row(y, four); row(y + RH, four)
        tot = lr_total(d)
        for a, b, k, v in zip(four, four[1:], ("PAYMENT TYPE", "TOTAL AMOUNT", "ADVANCE", "BALANCE AMT"),
                              (d["ftype"].upper(), money(tot), money(num(d["advance"])), money(lr_balance(d), "0") if tot else "")):
            lab(a, b, y, k, "c"); cell(a, b, y + RH, v, "c", 10.56)
        y += 2 * RH
        row(y, (x0, x1, x4, x6, x8)); lab(x0, x1, y, "TXN ID"); cell(x1, x4, y, d["txn"]); y += RH
        row(y, (x0, x1, x4, x5, x8)); lab(x0, x1, y, "BOOKED BY"); cell(x1, x4, y, d["booked_by"]); lab(x4, x5, y, "REMARK"); cell(x5, x8, y, d["remark"]); y += RH
        # ---- terms ----
        band(y, "TERMS & CONDITIONS"); y += RH
        for t in TERMS:
            box(x0, y, x8, y + RH)
            p, r_, q_ = t.partition("₹"); T(x0 + 2.5, y + 9.7, p, 7.68, A)
            if r_:   # rupee ka nishaan Arial jaise font mein nahi hota
                xx = x0 + 2.5 + stringWidth(p, A, 7.68)
                c.setFont("Dev", 7); c.drawString(xx, H - y - 9.7, "₹"); T(xx + stringWidth("₹", "Dev", 7) + 0.3, y + 9.7, q_, 7.68, A)
            y += RH
        gtop = y                      # yahan Gujarati "Nondh" lagti hai (119 pt)
        y = gtop + 119.3
        # ---- neeche: copy ka naam, sign, QR ----
        if COPY:
            cw = stringWidth(COPY, B, 10) + 16
            c.setLineWidth(0.9); c.setStrokeColorRGB(*BK); c.roundRect(x0, H - y - 24, cw, 16, 3)
            T(x0 + cw / 2, y + 19.5, COPY, 10, al="c")
        if d.get("sign", True) and os.path.exists(SIGN):
            T(400, y + 14, "For " + cfg("COMPANY_NAME"), 9, al="c", maxw=150)
            c.drawImage(ImageReader(SIGN), 345, H - y - 40, 110, 24, preserveAspectRatio=True, anchor="c", mask="auto")
            T(400, y + 48, "Authorised Signatory", 8, al="c")
        if mat:
            q = 46.0; n = len(mat); u = q / n; qx = x8 - q
            c.setFillColorRGB(*BK)
            for r_, line in enumerate(mat):
                for k_, v_ in enumerate(line):
                    if v_:
                        c.rect(qx + k_ * u, H - y - 5 - (r_ + 1) * u, u + 0.05, u + 0.05, stroke=0, fill=1)
            T(qx - 8, y + 30, "Scan QR", 8, al="r")
        c.showPage()
    c.save()
    # A4 par bithao (kinaron se thoda andar, taaki printer na kaate) aur Gujarati niyam jodo
    src = pymupdf.open(stream=buf.getvalue(), filetype="pdf"); guj = pymupdf.open(GUJ_TERMS); out = pymupdf.open()
    W, PH, m = 595.0, 842.0, 13.0
    top, left, wide = 6.4, 8.6, 581.5
    sc = min((W - 2 * m) / wide, (PH - 2 * m) / (H - top))
    ox, oy = (W - wide * sc) / 2 - left * sc, m - top * sc
    R = lambda a, b, e, f: pymupdf.Rect(ox + a * sc, oy + b * sc, ox + e * sc, oy + f * sc)
    for i in range(len(src)):
        pg = out.new_page(width=W, height=PH)
        pg.show_pdf_page(R(0, 0, 595.92, H), src, i)
        pg.show_pdf_page(R(left, gtop - 0.4, left + wide, gtop + 119.3), guj, 0)
    out.set_metadata({"title": f"RGP {d['lr_no']}", "author": cfg("COMPANY_NAME")})
    return out.tobytes(garbage=3, deflate=True)

def prep_png(data, ink=None, max_w=700):
    """Logo/signature ki photo ko transparent PNG banata hai (light ya kaale background se)."""
    from PIL import Image, ImageFilter, ImageDraw
    im = Image.open(io.BytesIO(data))
    im.load()
    if im.width > 1100:
        im = im.resize((1100, int(im.height * 1100 / im.width)), Image.LANCZOS)
    if im.mode in ("RGBA", "LA") and im.getchannel("A").getextrema()[0] < 250:
        out = im.convert("RGBA")
    else:
        g = im.convert("L")
        mean = g.resize((1, 1), Image.BOX).getpixel((0, 0))
        if mean > 100:      # halka background (safed/copy ka kaagaz), gehri lakeer
            import numpy as np
            a = np.asarray(im.convert("RGB")).astype(np.float32)
            gg = a.mean(axis=2)
            gi = Image.fromarray(gg.astype(np.uint8))
            bg = np.asarray(gi.filter(ImageFilter.MaxFilter(23)).filter(ImageFilter.GaussianBlur(18))).astype(np.float32)
            al = np.clip((np.clip(bg - gg, 0, 255) - 38) / 45.0, 0, 1)
            al = al ** 0.7                               # halki lakeer thodi gehri
            strong = al > 0.8
            if ink:
                col = tuple(ink)                         # signature: tay kiya hua ink rang
            else:                                        # logo: photo ka apna rang (aam taur par kaala)
                col = tuple(int(x) for x in (np.median(a[strong], axis=0) if strong.sum() > 50 else (0, 0, 0)))
            out = Image.new("RGBA", im.size, col + (0,))
            out.putalpha(Image.fromarray((al * 255).astype(np.uint8)))
        else:               # kaala background, patli outline wali lakeer
            mask = g.point(lambda v: 255 if v > 8 else 0).filter(ImageFilter.MaxFilter(3))
            fl = mask.copy()
            ImageDraw.floodfill(fl, (0, 0), 128)
            filled = fl.point(lambda v: 0 if v == 128 else 255).filter(ImageFilter.MinFilter(3))
            alpha = filled.filter(ImageFilter.GaussianBlur(1.2))
            out = Image.new("RGBA", im.size, tuple(ink or (10, 25, 140)) + (0,))
            out.putalpha(alpha)
    box = out.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()
    if box:
        m = 6
        out = out.crop((max(0, box[0] - m), max(0, box[1] - m), min(out.width, box[2] + m), min(out.height, box[3] + m)))
    if out.width > max_w:
        out = out.resize((max_w, int(out.height * max_w / out.width)), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


# ---------- WhatsApp par PDF bhejna (Meta WhatsApp Cloud API) ----------
def wa_ready():
    return bool(S.get("WA_TOKEN") and S.get("WA_PHONE_ID"))

def wa_number(raw):
    n = "".join(ch for ch in str(raw or "") if ch.isdigit())
    return "91" + n if len(n) == 10 else n

def send_wa(pdf_bytes, fname, to, caption, summary):
    """PDF ko WhatsApp par bhejta hai. WA_TEMPLATE ho to approved template (kabhi bhi chalta hai),
    warna seedha document (sirf tab jab samne wale ne pichhle 24 ghante mein business number ko message kiya ho)."""
    import requests
    ver = S.get("WA_API_VERSION", "v25.0")
    base = f"https://graph.facebook.com/{ver}/{S['WA_PHONE_ID']}"
    head = {"Authorization": "Bearer " + str(S["WA_TOKEN"])}
    r = requests.post(base + "/media", headers=head, timeout=60,
                      data={"messaging_product": "whatsapp", "type": "application/pdf"},
                      files={"file": (fname, pdf_bytes, "application/pdf")})
    if r.status_code >= 300:
        raise RuntimeError("PDF upload fail: " + r.text[:300])
    media_id = r.json()["id"]
    to = wa_number(to)
    if S.get("WA_TEMPLATE"):
        msg = {"messaging_product": "whatsapp", "to": to, "type": "template",
               "template": {"name": S["WA_TEMPLATE"], "language": {"code": S.get("WA_LANG", "en")},
                            "components": [
                                {"type": "header", "parameters": [{"type": "document", "document": {"id": media_id, "filename": fname}}]},
                                {"type": "body", "parameters": [{"type": "text", "text": summary}]}]}}
    else:
        msg = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "document",
               "document": {"id": media_id, "filename": fname, "caption": caption}}
    r = requests.post(base + "/messages", headers=head, json=msg, timeout=60)
    if r.status_code >= 300:
        raise RuntimeError(r.text[:400])
    return r.json()

def wa_after_download(pdf_bytes, fname, to, caption, summary):
    try:
        send_wa(pdf_bytes, fname, to, caption, summary)
        st.session_state["msg2"] = ("success", f"PDF WhatsApp par {wa_number(to)} ko bhej diya gaya.")
    except Exception as e:
        st.session_state["msg2"] = ("error", f"WhatsApp par nahi gaya: {e}")


MIME = {"wav": "audio/wav", "mp3": "audio/mp3", "m4a": "audio/aac", "aac": "audio/aac",
        "ogg": "audio/ogg", "opus": "audio/ogg", "oga": "audio/ogg", "flac": "audio/flac"}

def do_fill():
    ss = st.session_state
    text = ss.get("spoken", "").strip()
    g = ss.get("audio_gen", 0)
    up, mic = ss.get(f"upl_{g}"), ss.get(f"mic_{g}")
    src = up or mic
    try:
        if not (S.get("GEMINI_API_KEY") or S.get("ANTHROPIC_API_KEY")):
            ss["msg"] = ("error", "API key nahi mili. .streamlit/secrets.toml mein GEMINI_API_KEY daalein, phir app dobara chalayein. Tab tak form haath se bhar sakte hain.")
            return
        if src is not None:
            data = src.getvalue()
            h = hash(data)
            if ss.get("last_audio") != h or not text:
                ext = (src.name.rsplit(".", 1)[-1].lower() if up else "wav")
                mime = MIME.get(ext, "audio/wav")
                fname = "voice." + ("ogg" if ext in ("opus", "oga") else ext)
                ss["spoken"] = text = transcribe(data, mime, fname)
                ss["last_audio"] = h
        if not text:
            ss["msg"] = ("warning", "Pehle bolein, audio file upload karein ya likhein.")
            return
        filled = apply(extract(text))
        empty = [lab for k, lab in (("consignor", "Sender"), ("consignee", "Receiver"), ("frm", "Source city"), ("to", "Destination city"),
                                    ("ipack_0", "Goods"), ("freight", "Freight")) if not ss["f_" + k]]
        if filled:
            m = f"{len(filled)} field bhare: " + ", ".join(filled) + "."
            if empty:
                m += " Baaki haath se bharein: " + ", ".join(empty) + "."
            ss["msg"] = ("success", m + " Check karke theek karein.")
        else:
            ss["msg"] = ("warning", "Awaaz/text mein koi field nahi mila. Form haath se bhar sakte hain, ya dobara bolkar dekhein.")
    except Exception as e:
        ss["msg"] = ("error", f"Error: {e}")


def _more(cnt, mx, by):
    ss = st.session_state
    ss[cnt] = min(mx, max(1, ss[cnt] + by))
    for spec, name in ((IT, "n_items"), (DC, "n_docs")):
        if name == cnt and by < 0:
            for p, _ in spec:
                ss[f"f_{p}_{ss[cnt]}"] = ""

def _lr_key_del(key):
    """Edit mein LR ka number badla (ya purane number mein space tha) to purani entry hatao."""
    sb = _sb()
    if sb:
        import requests
        _chk(requests.delete(sb[0] + "/rest/v1/" + TABLE, headers=sb[1], params={"lr_no": "eq." + str(key)}, timeout=20))
    else:
        with db() as c:
            c.execute("delete from lr where lr_no=?", (str(key),))
    st.cache_data.clear()


def save_current(d, auto=False):
    """LR ko save/update karta hai. auto=True: PDF download par apne aap."""
    ss = st.session_state
    no = str(d.get("lr_no", "")).strip()
    d = dict(d, lr_no=no)   # LR number ke aage-peeche ka space hata do
    _old_edit = ss.get("edit_lr")
    if not no or not d["consignor"] or not d["consignee"]:
        ss["msg2"] = ("warning" if auto else "error", "RGP No, Sender aur Receiver zaroori hain" + (" - isliye LR save nahi hua." if auto else "."))
        return False
    try:
        if lr_exists(no) and _norm_no(_old_edit) != _norm_no(no):
            if no == ss.get("_auto_no"):
                raise LRTaken(no)
            ss["msg2"] = ("error", f"LR {no} pehle se saved hai, naya save nahi hua. LR number badlein, ya 'Saved LR' se use edit karein.")
            return False
        was = _norm_no(_old_edit) == _norm_no(no)
        lr_save(d, new=not was)
        if str(_old_edit or "").strip() and str(_old_edit) != no:   # number badla / purane mein space tha
            try:
                _lr_key_del(_old_edit)
            except Exception:
                pass
        ss["edit_lr"] = no
        ss["msg2"] = ("success", f"LR {no} " + ("update ho gaya." if was else "save ho gaya."))
        return True
    except LRTaken:
        if no == ss.get("_auto_no"):
            ss["_lr_no_next"] = next_lr_no()
            ss["msg2"] = ("warning", f"LR number {no} abhi abhi kisi aur ne le liya. Naya number {ss['_lr_no_next']} laga diya hai - Save dobara dabayein.")
        else:
            ss["msg2"] = ("error", f"LR {no} pehle se saved hai. Doosra number daalein.")
        return False
    except Exception as e:
        ss["msg2"] = ("error", f"LR save nahi hua: {e}")
        return False

def save_print_cb(d):
    """Save + Print: pehle LR save, phir print khulega."""
    if save_current(d):
        st.session_state["do_print_lr"] = True

def dl_cb(d, *wa):
    save_current(d, auto=True)
    if wa:
        wa_after_download(*wa)


def edit_lr_cb(d):
    for _pick_clear_ in ("consignor", "consignee", "frm", "to"):
        st.session_state["pick_" + _pick_clear_] = None
    ss = st.session_state
    _blank_form()
    for k in KEYS:
        ss["f_" + k] = str(d.get(k, "") or "")
    for ls, spec, mx, cnt in ((d.get("items") or [], IT, MAXI, "n_items"), (d.get("docs") or [], DC, MAXD, "n_docs")):
        ss[cnt] = max(1, min(len(ls), mx))
        for i, x in enumerate(ls[:mx]):
            for p, k in spec:
                ss[f"f_{p}_{i}"] = str(x.get(k, "") or "")
    ss["f_ftype"] = d.get("ftype") if d.get("ftype") in PAY else "To Pay"
    ss["f_mode"] = d.get("mode") if d.get("mode") in MODES else ""
    ss["f_kind"] = d.get("bill_kind") if d.get("bill_kind") in KINDS else "Sender"
    ss["f_runit"] = d.get("runit") if d.get("runit") in RATE_UNITS else "KG"
    ss["f_sign"] = bool(d.get("sign", True))
    for k in ("date", "load_date"):
        try:
            ss["f_" + k] = dt.date.fromisoformat(str(d.get(k)))
        except ValueError:
            ss["f_" + k] = dt.date.today() if k == "date" else None
    ss["f_branch"] = branch_of(d)
    ss["edit_lr"] = d["lr_no"]
    ss["page"] = "Naya LR"

def _lr_rate_cb():
    """LR form: Rate ya unit badla to Freight = Weight x Rate."""
    ss = st.session_state
    w, wu = parse_wt(ss.get("f_weight", ""))
    a = rate_amount(f"{w} {wu}" if w else "", ss.get("f_rate"), ss.get("f_runit"))
    if a is not None:
        ss["f_freight"] = f"{a:.2f}".rstrip("0").rstrip(".")


def reset_form():
    for _pick_clear_ in ("consignor", "consignee", "frm", "to"):
        st.session_state["pick_" + _pick_clear_] = None
    ss = st.session_state
    ss["edit_lr"] = None
    _blank_form()
    ss["spoken"] = ""; ss["last_audio"] = None
    g = ss.get("audio_gen", 0)
    for k in (f"mic_{g}", f"upl_{g}"):   # naya key = naya khaali mic/upload
        ss.pop(k, None)
    ss["audio_gen"] = g + 1


# ---------- BILL / INVOICE (har LR ka ek bill, GST invoice format) ----------
GST_STATES = {"01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya",
    "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "26": "Dadra & Nagar Haveli and Daman & Diu", "27": "Maharashtra", "29": "Karnataka", "30": "Goa",
    "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry", "35": "Andaman & Nicobar Islands",
    "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory"}
TAX_OPTS = {   # GST: RCM 5% ki table dikhe (total mein nahi judta) | Non GST: tax ka kuch nahi chhapta
    "RCM5": "GST (RCM 5%)",
    "NONE": "Non GST",
}

def tax_mode(v):
    """Purane bill/party mein 5%/12%/18% wala option tha - ab GST matlab RCM 5%."""
    v = str(v or "")
    return "RCM5" if v.startswith(("RCM", "FCM")) else "NONE"
TAX_RATE = {"NONE": 0, "RCM5": 5, "FCM5": 5, "FCM12": 12, "FCM18": 18}

def state_of(gstin, fallback=""):
    """GSTIN ke pehle 2 ank se state code. Na ho to fallback code."""
    g = str(gstin or "").strip()
    code = g[:2] if len(g) >= 2 and g[:2].isdigit() else str(fallback or "")
    return code, GST_STATES.get(code, "")

def inr(x):
    """Indian style: 1,23,456.00"""
    v = round(float(x or 0) + 1e-9, 2)
    neg = v < 0; v = abs(v)
    whole, dec = f"{v:.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        whole = head + "," + tail
    return ("-" if neg else "") + whole + "." + dec

_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]
def _w99(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))
def _w999(n):
    h, r = divmod(n, 100)
    return ((_ONES[h] + " Hundred" + (" " if r else "")) if h else "") + (_w99(r) if r else "")
def words_in(n):
    n = int(n)
    if n == 0:
        return "Zero"
    out = []
    for div, name in ((10 ** 7, "Crore"), (10 ** 5, "Lakh"), (1000, "Thousand")):
        q, n = divmod(n, div)
        if q:
            out.append((words_in(q) if q > 99 else _w99(q)) + " " + name)
    if n:
        out.append(_w999(n))
    return " ".join(out)
def amount_words(x):
    v = round(float(x or 0) + 1e-9, 2)
    r, p = int(v), int(round((v - int(v)) * 100))
    return "INR " + words_in(r) + (f" and {words_in(p)} paise" if p else "") + " Only"

def tax_calc(b):
    """(rate, igst?, taxable, half/igst amount, total tax, grand total)"""
    mode = tax_mode(b.get("tax")); rate = TAX_RATE.get(mode, 0)
    taxable = num(b.get("amount"))
    comp = state_of(cfg("GSTIN"), "24")[0] or "24"
    buyer = b.get("buyer_state") or comp
    igst = buyer != comp
    tax = round(taxable * rate / 100, 2)
    grand = taxable + (tax if mode.startswith("FCM") else 0)
    return rate, igst, taxable, tax, grand

def fmt_d(x):
    try:
        return dt.date.fromisoformat(str(x)).strftime("%d-%b-%y")
    except ValueError:
        return str(x or "")

# ---- chhoti key-value jagah (online: Supabase special row, laptop: settings) ----
def kv_get(key):
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + f"/rest/v1/{TABLE}?select=data&lr_no=eq.{key}", headers=sb[1], timeout=20)
        _chk(r)
        rows = r.json()
        return rows[0]["data"] if rows else ""
    with db() as c:
        r = c.execute("select v from settings where k=?", (key,)).fetchone()
    return r[0] if r and r[0] else ""

def kv_set(key, val):
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + f"/rest/v1/{TABLE}?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": key, "data": val, "updated": "2000-01-01T00:00:00Z"})
        _chk(r)
        return
    with db() as c:
        c.execute("insert or replace into settings values(?,?)", (key, val))

PARTY_KEY = "__BILL_PARTIES__"
def _party_row(code):
    return PARTY_KEY if code == HO else f"{PARTY_KEY}{code}"

def parties_of(code, fresh=False):
    """Ek branch ki party list."""
    return json.loads((kv_get if fresh else _kv_soft)(_party_row(code)) or "{}")

def parties_put(code, p):
    kv_set(_party_row(code), json.dumps(p, ensure_ascii=False)); _kv_soft.clear(); party_names.clear(); place_names.clear()

def bill_parties():
    """Is user ki branch ki parties; admin 'Sabhi branch' par ho to sabki."""
    sc = cur_scope(); out = {}
    try:
        for c in ([sc] if sc else list(branches())[::-1]):
            out.update(parties_of(c))
    except Exception:
        pass
    return out

def party_codes(key):
    """Ye party kis kis branch ki list mein hai (badalne / hatane ke liye). Kahin na ho to nayi entry wali branch."""
    sc = cur_scope()
    return [sc] if sc else [c for c in branches() if key in parties_of(c)] or [HO]

def bill_party_save(name, addr, gstin, state, tax, code=None):
    if not str(name).strip():
        return
    code = code or my_branch()
    p = parties_of(code, True)
    rec = dict(p.get(_pkey(name), {}))
    if rec.get("addr") and str(addr).strip() == full_addr(rec.get("addr"), rec.get("city")):
        addr = rec["addr"]
    rec.update({"name": str(name).strip(), "addr": addr, "gstin": str(gstin).strip().upper(), "state": state, "tax": tax})
    p[_pkey(name)] = rec
    parties_put(code, p)

def bill_party_delete(name):
    for c in party_codes(_pkey(name)):
        p = parties_of(c, True)
        if p.pop(_pkey(name), None) is not None:
            parties_put(c, p)

def bill_numbers(skip_lr=None, rows=None):
    out = {}
    try:
        for x in (rows if rows is not None else lr_everyone()):
            b = x.get("bill") or {}
            if b.get("inv_no") and _norm_no(x["lr_no"]) != _norm_no(skip_lr):
                out[_norm_no(b["inv_no"])] = x["lr_no"]
    except Exception:
        pass
    return out

def next_bill_no(code=HO):
    own = (branches().get(code) or {}).get("bill_prefix") or ""          # branch ka apna prefix ho to alag ginti
    pres = [str(b.get("bill_prefix") or "").upper() for b in branches().values() if b.get("bill_prefix")]
    pre = own or cfg("BILL_PREFIX", "INV/")
    try:
        start = int(cfg("BILL_START", "1") or 1)
    except ValueError:
        start = 1
    best = None   # sabse bada (aakhri) bill number - prefix chahe jo ho
    for k in bill_numbers():
        m = re.search(r"(\d+)$", k)
        if m and (k[:m.start()] != own.upper() if own else k[:m.start()] in pres):
            continue
        if m and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), k[:m.start()], len(m.group(1)))
    if best is None or best[0] < start:
        return f"{pre}{start}"
    n, p, w = best   # jaise aakhri 234 tha to 235 (aage ke 0 bhi wahi rahenge: 009 -> 010)
    return f"{p}{str(n + 1).zfill(w)}"

def lr_line(d):
    """Ek LR se bill ki ek line: LR no, description, quantity, amount (freight + baaki saare charges)."""
    qty = f"{d.get('packages')} Units" if d.get("packages") else "1 Fixed"
    if d.get("wunit") in ("MT", "KG"):
        m = re.search(r"\d[\d,]*(?:\.\d+)?", str(d.get("weight") or ""))
        if m:
            qty = f"{m.group(0)} {d['wunit']}"
    total = lr_total(d)
    descr = f"{d.get('consignor', '')} {d.get('frm', '')} TO {d.get('consignee', '')} {d.get('to', '')}"
    extra = [f"{t.title().replace('Pod', 'POD')} {money(num(d.get(k)))}" for k, t in CHARGES if num(d.get(k))]
    if len(extra) > 1:
        descr += " (" + ", ".join(extra) + ")"
    rate, unit = str(d.get("rate", "") or ""), d.get("runit") if d.get("runit") in RATE_UNITS else "FIXED"
    if rate_amount(qty, rate, unit) != total:   # baaki charges bhi hain - rate x quantity amount se nahi milega
        rate, unit = "", (d["wunit"] if d.get("wunit") in ("MT", "KG") and qty.endswith(d["wunit"]) else "FIXED")
    return {"lr_no": str(d.get("lr_no", "")), "descr": re.sub(r"\s+", " ", descr).strip().upper(), "qty": qty,
            "rate": rate, "runit": unit, "amount": f"{total:.2f}".rstrip("0").rstrip(".") if total else ""}

RATE_UNITS = {"MT": "Per MT", "KG": "Per KG", "FIXED": "Fixed"}

def rate_txt(x):
    """Bill par rate: jaise '850.00/MT' ya '2.50/KG'; rate na ho to khaali."""
    r = num(x.get("rate"))
    if not r:
        return ""
    u = str(x.get("runit") or "").upper()
    return inr(r) + (f"/{u}" if u in ("MT", "KG") else "")

def rate_amount(qty, rate, unit):
    """Quantity x Rate (MT/KG badal kar). Fixed ho to rate hi amount. Na bane to None."""
    r = num(rate)
    if not r:
        return None
    unit = str(unit or "").upper()
    if unit == "FIXED":
        return round(r, 2)
    m = re.match(r"\s*([\d,]*\.?\d+)\s*([A-Za-z]*)", str(qty or ""))
    if not m:
        return None
    q = float(m.group(1).replace(",", "")); qu = m.group(2).upper()
    if qu == "MT" and unit == "KG":
        q *= 1000
    elif qu == "KG" and unit == "MT":
        q /= 1000
    return round(q * r, 2)

def bill_lines(d, b):
    """Bill ki saari lines (purane ek-LR wale bill ke liye bhi)."""
    ls = [x for x in (b.get("lines") or []) if isinstance(x, dict)]
    if ls:
        return ls
    return [{"lr_no": str(d.get("lr_no", "")), "descr": b.get("descr", ""), "qty": b.get("qty", ""),
             "rate": b.get("rate", ""), "runit": b.get("runit", ""), "amount": b.get("amount", "")}]

def qty_total(lines):
    """Sab line ka unit ek ho to jod (jaise 3 Fixed), warna khaali."""
    tot, unit = 0.0, None
    for ln in lines:
        m = re.match(r"\s*([\d,]*\.?\d+)\s*(.*)$", str(ln.get("qty", "") or ""))
        if not m:
            return ""
        u = m.group(2).strip().upper()
        if unit is None:
            unit = u
        elif u != unit:
            return ""
        tot += float(m.group(1).replace(",", ""))
    if unit is None:
        return ""
    u0 = next((re.match(r"\s*[\d,.]+\s*(.*)$", str(l.get("qty"))).group(1).strip() for l in lines), unit)
    return f"{tot:g} {u0}"

BT_KIND = {"Sender": "Consignor", "Receiver": "Consignee", "Other": "Doosri party"}
BT_WHO = {"Consignor": "consignor", "Consignee": "consignee", "Doosri party": "billto"}
BT_LABEL = {"Consignor": "Sender (Consignor)", "Consignee": "Receiver (Consignee)", "Doosri party": "Doosri party"}

def full_addr(addr, city):
    """Bill ka address: address + city (city pehle se likhi ho to dobara nahi)."""
    addr, city = str(addr or "").strip(), str(city or "").strip()
    return addr if not city or city.lower() in addr.lower() else (addr + "\n" + city).strip()

def bill_defaults(d):
    """LR se bill ke shuru ke details."""
    ln = lr_line(d)
    qty, descr = ln["qty"], ln["descr"]
    return {"lines": [ln], "lrs": [str(d.get("lr_no", ""))], "inv_no": next_bill_no(branch_of(d)), "inv_date": str(dt.date.today()),
            "bill_to": BT_KIND.get(d.get("bill_kind"), "Consignor"), "buyer": d.get("billto") or d.get("consignor", ""), "ship_same": True, "shipto": d.get("consignee", ""),
            "dn": d.get("lr_no", ""), "dn_date": str(d.get("date", "")), "disp_doc": d.get("lr_no", ""),
            "through": "BY TRUCK", "dest": d.get("to", ""), "vehicle": d.get("truck", ""),
            "ref": "", "order": "", "other": "", "lading": "", "remarks": "",
            "descr": descr, "hsn": "996791", "qty": qty,
            "amount": ln["amount"], "sign": True}

def _rupee(c, x, y, sz):
    """Rupee ka nishaan (Helvetica mein nahi hota), x,y = baseline ka baayan kona."""
    w = sz * 0.55; t = y + sz * 0.70
    c.setLineWidth(sz * 0.07); c.setStrokeColorRGB(0, 0, 0)
    c.line(x, t, x + w, t); c.line(x, t - sz * 0.22, x + w, t - sz * 0.22)
    p = c.beginPath(); p.moveTo(x, t); p.curveTo(x + w * 0.95, t, x + w * 0.95, t - sz * 0.42, x, t - sz * 0.42)
    c.drawPath(p, stroke=1, fill=0)
    c.line(x, t - sz * 0.42, x + w * 0.8, y)
    return w + sz * 0.25

BANK_FIELDS = [("BANK_HOLDER", "Bank A/c Holder (khaali = bill par nahi chhapega)", ""), ("BANK_NAME", "Bank ka naam", ""), ("BANK_AC", "Bank A/c No.", ""),
               ("BANK_BRANCH", "Bank Branch", ""), ("BANK_IFSC", "IFS Code", "")]

def bank_details():
    return [(lab, cfg(k, dflt).strip()) for (k, _l, dflt), lab in zip(BANK_FIELDS, ("A/c Holder", "Bank Name", "A/c No.", "Branch", "IFS Code"))
            if cfg(k, dflt).strip()]

def stamp_parts():
    """Stamp ko do hisson mein kaato (upar naam, neeche Proprietor) - beech mein sign ki jagah."""
    from PIL import Image
    im = Image.open(STAMP).convert("RGBA")
    al, w_ = im.getchannel("A").tobytes(), im.width
    rows = [max(al[y * w_:(y + 1) * w_]) > 60 for y in range(im.height)]
    ys = [y for y, r in enumerate(rows) if r]
    cut = None
    for p, q in zip(ys, ys[1:]):
        if q - p > im.height * 0.08 and (cut is None or q - p > cut[1] - cut[0]):
            cut = (p, q)
    pieces = [im.crop((0, 0, im.width, cut[0] + 3)), im.crop((0, cut[1] - 3, im.width, im.height))] if cut else [im]
    out = []
    for pc in pieces:
        bio = io.BytesIO(); pc.save(bio, "PNG"); bio.seek(0); out.append((bio, pc.height))
    return out, im.width

def make_bill_pdf(d, b):
    """Tax Invoice - halke hare patte, A4."""
    W, H = 595.0, 842.0
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(f"Invoice {b.get('inv_no', '')}")
    BLUE, BLUE2, LINE = (0.87, 0.94, 0.89), (0.72, 0.86, 0.77), (0.20, 0.40, 0.28)
    NAVY, ORANGE, BLACK = (0.08, 0.32, 0.19), (0.56, 0.23, 0.16), (0, 0, 0)
    B, R = "Helvetica-Bold", "Helvetica"
    X0, X1 = 16.0, 579.0
    XR = 352.0   # daayein khane ki shuruat
    Y = lambda y: H - y

    def T(x, y, s, sz=7.5, f=B, al="l", maxw=None, col=BLACK):
        s = str(s or "")
        if not s:
            return
        draw_text(c, x, Y(y), s, sz, f, al, maxw, col)
    def KV(x, y, k, v, maxw=200, sz=7.5):
        """'Label: value' - label neela, value kaala."""
        k = k + ":"
        T(x, y, k, sz, B, col=NAVY)
        T(x + stringWidth(k, B, sz) + 4, y, v, sz, B, maxw=max(20, maxw - stringWidth(k, B, sz) - 4))
    def L(x1, y1, x2, y2, w=0.6):
        c.setStrokeColorRGB(*LINE); c.setLineWidth(w); c.line(x1, Y(y1), x2, Y(y2))
    def BAND(y1, y2, col=BLUE, x1=X0, x2=X1):
        c.setFillColorRGB(*col); c.rect(x1, Y(y2), x2 - x1, y2 - y1, stroke=0, fill=1)
    def wrap(s, f, sz, w):
        out = []
        for part in str(s or "").split("\n"):
            f = indic(part) or f
            out += simpleSplit(part, f, sz, w) or [""]
        return out

    COMPANY = cfg("COMPANY_NAME", "Your Transport Company")
    cg = str(cfg("GSTIN")).strip().upper()
    ccode, cstate = state_of(cg, "24")
    rate, igst, taxable, tax, grand = tax_calc(b)
    mode = tax_mode(b.get("tax"))
    blines = bill_lines(d, b)
    lrs = b.get("lrs") or [str(d.get("lr_no", ""))]
    copies = [x.strip().upper() for x in str(cfg("BILL_COPIES", "ORIGINAL FOR RECIPIENT")).split(",") if x.strip()] or [""]

    for COPY in copies:
        c.setFillColorRGB(1, 1, 1); c.rect(0, 0, W, H, stroke=0, fill=1)
        BAND(10, 14)
        if COPY:
            T(X1, 24, f"({COPY})", 7.5, B, "r")
        T(W / 2, 33, "INVOICE", 10, B, "c", col=NAVY)

        # ---------- company patti ----------
        BAND(38, 106)
        if os.path.exists(LOGO):
            try:
                c.drawImage(ImageReader(LOGO), X0 + 4, Y(102), 92, 60, preserveAspectRatio=True, anchor="c", mask="auto")
            except Exception:
                pass
        T(W / 2 + 40, 64, COMPANY.upper(), 27, B, "c", maxw=440, col=ORANGE)   # bada naam
        yy = 77
        for ln in wrap(cfg("COMPANY_ADDRESS").upper().replace("\n", ", "), B, 7.5, 420)[:2]:
            T(W / 2 + 40, yy, ln, 7.5, B, "c", maxw=440); yy += 9
        mob = ", ".join(m.strip() for m in str(cfg("MOBILES")).split(",") if m.strip())
        info = "  |  ".join(x for x in (f"Mob: {mob}" if mob else "", cfg("EMAIL"), f"PAN: {cfg('PAN')}" if cfg("PAN") else "") if x)
        if info:
            T(W / 2 + 40, min(yy, 102), info, 7, B, "c", maxw=440)
        BAND(106, 119, BLUE2)
        T(W / 2, 115.5, f"GSTIN/UIN: {cg}" + (f"      State Name: {cstate}, Code: {ccode}" if cstate else ""), 8, B, "c")
        L(X0, 106, X1, 106); L(X0, 119, X1, 119)

        # ---------- Buyer + Invoice ki details ----------
        def party(y0, label, name, addr, gstin, scode, with_gst=True):
            T(X0 + 6, y0, label, 7.5, B, col=NAVY)
            yv = y0 + 10
            T(X0 + 6, yv, str(name or "").upper(), 8, B, maxw=XR - X0 - 16); yv += 9.5
            for ln in wrap(str(addr or "").upper(), B, 7.2, XR - X0 - 16)[:4]:
                T(X0 + 6, yv, ln, 7.2, B); yv += 9
            sname = GST_STATES.get(scode or "", "")
            if sname:
                T(X0 + 6, yv, f"State Name: {sname}   Code: {scode}", 7.2, B); yv += 9
            if gstin and with_gst:
                KV(X0 + 6, yv, "GSTIN/UIN", gstin, 300, 7.2); yv += 9
            return yv
        y0 = 129
        ly = party(y0, "Buyer (Bill to)", b.get("buyer"), b.get("buyer_addr"), b.get("buyer_gstin"), b.get("buyer_state"))
        lr_txt = ", ".join(lrs) if len(lrs) <= 4 else f"{lrs[0]} ... {lrs[-1]} ({len(lrs)} LR)"
        ry = y0
        for k, v in (("Invoice No.", b.get("inv_no")), ("Dated", fmt_d(b.get("inv_date"))), ("LR No.", lr_txt),
                     ("Buyer's Order No.", b.get("order")), ("Reference No. & Date.", b.get("ref"))):
            KV(XR, ry, k, v, X1 - XR - 6); ry += 10
        y1 = max(ly, ry) + 2
        L(X0, y1, X1, y1); L(XR - 8, 119, XR - 8, y1)

        # ---------- Consignee (neeli patti) ----------
        if b.get("ship_same", True):
            sn, sa, sg, ss_ = b.get("buyer"), b.get("buyer_addr"), b.get("buyer_gstin"), b.get("buyer_state")
        else:
            sn, sa, sg, ss_ = b.get("shipto"), b.get("ship_addr"), b.get("ship_gstin"), b.get("ship_state")
        h2 = 10 + 9.5 + 9 * len(wrap(str(sa or "").upper(), B, 7.2, XR - X0 - 16)[:4]) + (9 if GST_STATES.get(ss_ or "") else 0) + 6
        BAND(y1, y1 + h2)
        party(y1 + 10, "Consignee (Ship to)", sn, sa, sg, ss_, with_gst=False)
        if sg:
            KV(XR, y1 + 10, "GSTIN/UIN", sg, X1 - XR - 6)
        y2 = y1 + h2
        L(X0, y2, X1, y2)

        # ---------- Dispatch ----------
        left = (("Delivery Note", b.get("dn")), ("Delivery Note Date", fmt_d(b.get("dn_date"))), ("Dispatch Doc No.", b.get("disp_doc")),
                ("Dispatched through", b.get("through")))
        right = (("Destination", b.get("dest")), ("Motor Vehicle No.", b.get("vehicle")), ("Bill of Lading/LR-RR No.", b.get("lading")),
                 ("Other References", b.get("other")))
        yy = y2 + 10
        for (k1, v1), (k2, v2) in zip(left, right):
            KV(X0 + 6, yy, k1, v1, XR - X0 - 16); KV(XR, yy, k2, v2, X1 - XR - 6); yy += 10
        y3 = yy
        L(X0, y3, X1, y3)

        # ---------- Bill QR ----------
        QS = 92.0 if len(blines) <= 12 else 64.0   # bahut LR hon to QR chhota, items ko jagah
        XB = X0 + 150          # bank details yahan se (QR ke baju mein)
        XQ = X1 - QS - 12      # QR yahan se
        BAND(y3 + 6, y3 + 19, BLUE, X0, X0 + 120)
        T(X0 + 6, y3 + 15.5, "Bill QR", 9, B, col=NAVY)
        for k_, ln in enumerate(wrap("Is QR ko phone se scan karke ye bill dekhein.", R, 7.2, XB - X0 - 14)):
            T(X0 + 6, y3 + 34 + 9 * k_, ln, 7.2, R)
        for k_, ln in enumerate(wrap(f"Scan this QR to view invoice {b.get('inv_no', '')}.", R, 7.2, XB - X0 - 14)):
            T(X0 + 6, y3 + 58 + 9 * k_, ln, 7.2, R)
        bank = bank_details()
        bh = 0
        if bank:
            # bank details alag rang mein highlight: halka peela dabba, orange heading, value gehre laal bold
            HL, HEAD, VAL, BS = (0.99, 0.95, 0.92), (0.56, 0.23, 0.16), (0.45, 0.08, 0.05), 7.8
            bw = XQ - XB - 18
            rows = []
            for k, v in bank:
                if k == "Branch":
                    rows.append(("Branch:", None))
                    rows += [(None, ln) for ln in wrap(v.upper(), B, BS, bw)[:4]]
                else:
                    rows.append((k, v.upper() if k != "Bank Name" else v))
            bh = 30 + 10 * len(rows)
            BAND(y3 + 1, y3 + bh - 2, HL, XB + 1, XQ - 7)
            BAND(y3 + 4, y3 + 19, HEAD, XB + 1, XQ - 7)
            T(XB + 6, y3 + 15, "COMPANY'S BANK DETAILS", 9, B, col=(1, 1, 1))
            yb = y3 + 31
            for k, v in rows:
                if v is None:
                    T(XB + 6, yb, k, BS, B, col=NAVY)
                elif k is None:
                    T(XB + 6, yb, v, BS, B, col=VAL)
                else:
                    T(XB + 6, yb, k + ":", BS, B, col=NAVY)
                    kw = stringWidth(k + ":", B, BS) + 4
                    T(XB + 6 + kw, yb, v, BS + (0.6 if k in ("A/c No.", "IFS Code") else 0), B, col=VAL, maxw=bw - kw)
                yb += 10
            L(XB, y3, XB, y3 + max(QS + 8, bh)); L(XQ - 6, y3, XQ - 6, y3 + max(QS + 8, bh))
        try:
            _draw_qr(c, bill_qr_payload(d, b), X1 - QS - 8, y3 + 4, QS, H)
        except Exception:
            pass
        y4 = y3 + max(QS + 8, bh)

        # ---------- neeche se upar: footer, sign, declaration, remarks/bank, tax, words, total ----------
        FOOT = 830.0
        BAND(FOOT - 12, FOOT); T(W / 2, FOOT - 3.5, "This is a Computer Generated Invoice", 8, B, "c", col=NAVY)
        has_stamp = os.path.exists(STAMP)
        s_top = FOOT - 12 - (74 if has_stamp else 60)
        L(X0, s_top, X1, s_top); L(W / 2, s_top, W / 2, FOOT - 12)
        T(X0 + 6, s_top + 11, "Customer's Seal and Signature", 7.5, B, col=NAVY)
        if has_stamp:
            # rubber stamp: upar company ka naam, neeche Proprietor - beech mein jagah banakar sign Proprietor ke upar
            SW_ = 186.0
            try:
                parts, pw = stamp_parts()
                k_ = SW_ / pw
                sx = X1 - SW_ - 8
                (top, th), (bot, bh_) = parts[0], parts[-1]
                c.drawImage(ImageReader(top), sx, Y(s_top + 5 + th * k_), SW_, th * k_, mask="auto")
                c.drawImage(ImageReader(bot), sx, Y(FOOT - 15), SW_, bh_ * k_, mask="auto")
                g_top, g_bot = s_top + 5 + th * k_, FOOT - 15 - bh_ * k_   # sign ki jagah
            except Exception:
                g_top, g_bot = s_top + 20, FOOT - 30
            if b.get("sign", True) and os.path.exists(SIGN):
                try:
                    c.drawImage(ImageReader(SIGN), X1 - 8 - 120, Y(g_bot - 1), 110, g_bot - g_top - 2, preserveAspectRatio=True, anchor="c", mask="auto")
                except Exception:
                    pass
        else:
            T(X1 - 6, s_top + 11, f"for {COMPANY.upper()}", 7.5, B, "r", maxw=W / 2 - 20, col=ORANGE)
            if b.get("sign", True) and os.path.exists(SIGN):
                try:
                    c.drawImage(ImageReader(SIGN), X1 - 160, Y(s_top + 49), 140, 34, preserveAspectRatio=True, anchor="c", mask="auto")
                except Exception:
                    pass
            T(X1 - 6, FOOT - 16, "Authorised Signatory", 7.5, B, "r", col=NAVY)
        d_top = s_top - 24
        T(X0 + 6, d_top + 9, "Declaration", 7.5, B, col=NAVY)
        T(X0 + 6, d_top + 19, "We declare that this invoice shows the actual price of the services described and that all particulars are true and correct.", 7, B, maxw=X1 - X0 - 12)
        bank = []   # bank details ab QR ke baju mein
        rem = re.sub(r"\s+", " ", str(b.get("remarks", "") or "")).strip()
        rb_h = 0
        if bank or rem:
            rl = wrap(rem.upper(), B, 7, X1 - X0 - 20)[:3] if rem else []
            rb_h = 14 + 9 * max(len(bank), len(rl), 1) + 4
            rb_top = d_top - rb_h
            L(X0, d_top, X1, d_top)
            if rem:
                T(X0 + 6, rb_top + 10, "Remarks", 7.5, B, col=NAVY)
                for k_, ln in enumerate(rl):
                    T(X0 + 6, rb_top + 20 + 9 * k_, ln, 7, B)
            if bank:
                T(XR, rb_top + 10, "Company's Bank Details", 7.5, B, col=NAVY)
                for k_, (k, v) in enumerate(bank):
                    KV(XR, rb_top + 20 + 9 * k_, k, v, X1 - XR - 6, 7)
            d_top = rb_top
        L(X0, d_top, X1, d_top)
        # tax analysis
        tx_top = d_top
        if mode != "NONE":
            th = 13 + 22 + 12 + 12 + 13 + (11 if mode.startswith("RCM") else 0)
            tx_top = d_top - th
            yt = tx_top
            BAND(yt, yt + 13); T(W / 2, yt + 9.5, "Tax Analysis", 8, B, "c", col=NAVY); L(X0, yt + 13, X1, yt + 13)
            yh = yt + 13
            if igst:
                cols = [X0, 300, 380, 430, 505, X1]
                heads = [("HSN/SAC", 0, 1), ("Taxable Value", 1, 2), ("IGST", 2, 4), ("Total Tax Amount", 4, 5)]
            else:
                cols = [X0, 250, 320, 355, 415, 450, 510, X1]
                heads = [("HSN/SAC", 0, 1), ("Taxable Value", 1, 2), ("CGST", 2, 4), ("SGST/UTGST", 4, 6), ("Total Tax Amount", 6, 7)]
            BAND(yh, yh + 22, (0.93, 0.97, 0.94))
            for lab, a_, b_ in heads:
                mid = (cols[a_] + cols[b_]) / 2
                if b_ - a_ == 2:
                    T(mid, yh + 9, lab, 7.3, B, "c", col=NAVY); L(cols[a_], yh + 11, cols[b_], yh + 11)
                    T((cols[a_] + cols[a_ + 1]) / 2, yh + 19, "Rate", 6.8, B, "c", col=NAVY)
                    T((cols[a_ + 1] + cols[b_]) / 2, yh + 19, "Amount", 6.8, B, "c", col=NAVY)
                else:
                    T(mid, yh + 14, lab, 7.3, B, "c", col=NAVY)
            half = round(tax / 2, 2); other = round(tax - half, 2)
            r1, r2 = yh + 22, yh + 34
            L(X0, r1, X1, r1); L(X0, r2, X1, r2); L(X0, r2 + 12, X1, r2 + 12)
            for xv in cols[1:-1]:
                L(xv, yh + (11 if xv in (cols[3],) or (not igst and xv == cols[5]) else 0), xv, r2 + 12)
            T(X0 + 6, r1 + 9, b.get("hsn"), 7.3, B)
            vals = ([inr(taxable), f"{rate:g}%", inr(tax), inr(tax)] if igst else
                    [inr(taxable), f"{rate / 2:g}%", inr(half), f"{rate / 2:g}%", inr(other), inr(tax)])
            for k_, v in enumerate(vals):
                T(cols[k_ + 2] - 4, r1 + 9, v, 7.3, B, "r")
            T(cols[1] - 6, r2 + 9, "Total", 7.5, B, "r")
            tvals = ([inr(taxable), "", inr(tax), inr(tax)] if igst else [inr(taxable), "", inr(half), "", inr(other), inr(tax)])
            for k_, v in enumerate(tvals):
                T(cols[k_ + 2] - 4, r2 + 9, v, 7.5, B, "r")
            yw = r2 + 12
            BAND(yw, yw + 13); L(X0, yw + 13, X1, yw + 13)
            KV(X0 + 6, yw + 9.5, "Tax Amount (in words)", amount_words(tax), X1 - X0 - 12, 7.5)
            if mode.startswith("RCM"):
                T(X0 + 6, yw + 22, "Amount of tax subject to Reverse Charge: Yes", 7.3, B, col=NAVY)
            L(X0, tx_top, X1, tx_top)
        # amount in words
        aw_top = tx_top - 14
        BAND(aw_top, tx_top); L(X0, aw_top, X1, aw_top)
        KV(X0 + 6, aw_top + 10, "Amount Chargeable (in words)", amount_words(grand), X1 - X0 - 60, 7.5)
        T(X1 - 6, aw_top + 10, "E. & O.E", 7.3, "Helvetica-BoldOblique", "r")
        tot_b, tot_t = aw_top, aw_top - 24   # Total line oonchi (bada font)

        # ---------- items ----------
        CX = [X0, 38, 84, 336, 384, 436, 500, X1]
        ih = y4 + 22
        BAND(y4, ih); L(X0, y4, X1, y4); L(X0, ih, X1, ih)
        for k_, (lab, a_) in enumerate((("Sl", 0), ("Bilty No.", 1), ("Description of Services", 2), ("HSN/SAC", 3),
                                         ("Quantity", 4), ("Rate", 5), ("Amount", 6))):
            T((CX[a_] + CX[a_ + 1]) / 2, y4 + 14, lab, 7.5, B, "c", col=NAVY)
        avail = tot_t - ih - 10
        pitch = None
        for fs in (8.5, 8, 7.5, 7, 6.5, 6, 5.5):
            lh = fs + 2.5
            wraps = [wrap(str(x.get("descr", "")).upper(), B, fs, CX[3] - CX[2] - 10)[:4] for x in blines]
            need = sum(max(1, len(w)) * lh + 4 for w in wraps)
            if need <= avail:
                break
        if need > avail:
            wraps = [w[:1] for w in wraps]; pitch = avail / max(1, len(blines))
        ly = ih + 6 + fs
        for i_, (x, w) in enumerate(zip(blines, wraps)):
            y_ = ly
            T((CX[0] + CX[1]) / 2, y_, str(i_ + 1), min(fs, 8), B, "c")
            T(CX[1] + 3, y_, x.get("lr_no"), min(fs, 8), B, maxw=CX[2] - CX[1] - 5)
            for ln in (w or [""]):
                T(CX[2] + 5, ly, ln, fs, B); ly += lh
            T((CX[3] + CX[4]) / 2, y_, b.get("hsn"), min(fs, 8), B, "c", maxw=CX[4] - CX[3] - 4)
            T((CX[4] + CX[5]) / 2, y_, x.get("qty"), min(fs, 8), B, "c", maxw=CX[5] - CX[4] - 4)
            T((CX[5] + CX[6]) / 2, y_, rate_txt(x), min(fs, 8), B, "c", maxw=CX[6] - CX[5] - 4)
            T(X1 - 5, y_, inr(num(x.get("amount"))), fs, B, "r", maxw=X1 - CX[6] - 8)
            ly += 4
            if pitch:
                ly = y_ + pitch
        L(X0, tot_t, X1, tot_t)
        for xv in CX[1:-1]:
            L(xv, y4, xv, tot_b)
        T(CX[3] - 6, tot_t + 17.5, "TOTAL", 14, B, "r", col=NAVY)
        T((CX[4] + CX[5]) / 2, tot_t + 16.5, qty_total(blines) if len(blines) > 1 else b.get("qty"), 10, B, "c", maxw=CX[5] - CX[4] - 4)
        gs = inr(grand); gsz = 13.5
        while stringWidth(gs, B, gsz) + gsz + 8 > X1 - CX[6] - 6 and gsz > 6:
            gsz -= 0.5
        gw = stringWidth(gs, B, gsz)
        T(X1 - 5, tot_t + 17, gs, gsz, B, "r")
        _rupee(c, X1 - 5 - gw - gsz, Y(tot_t + 17), gsz - 1)

        # bahar ka border
        c.setStrokeColorRGB(*LINE); c.setLineWidth(1.0); c.rect(X0, Y(FOOT), X1 - X0, FOOT - 38)
        c.showPage()
    c.save()
    return fit_a4(buf.getvalue(), landscape=False)   # A4 page par, kinaron se andar

# ---- Bill ka QR: scan karne par yahi bill khulta hai (LR wale QR jaisa) ----
_BF = ["inv_no", "inv_date", "buyer", "buyer_addr", "buyer_gstin", "buyer_state", "ship_same", "shipto", "ship_addr",
       "ship_gstin", "ship_state", "dn", "dn_date", "disp_doc", "through", "dest", "vehicle", "ref", "order", "other",
       "lading", "descr", "hsn", "qty", "amount", "tax", "sign", "rate", "runit"]

def bill_token(d, b, addr_max=None):
    vals = []
    for k in _BF:
        v = b.get(k, "")
        if k in ("ship_same", "sign"):
            v = "1" if v in (True, "1", None) or (k == "ship_same" and v == "") else "0"
        v = _clean(v)
        if addr_max and k in ("buyer_addr", "ship_addr"):
            v = v[:addr_max]
        vals.append(v)
    ls = b.get("lines") or []
    if len(ls) > 1:   # kai LR wala bill: lines bhi (description chhoti)
        vals.append("\x1e".join("\x1d".join(_clean(x.get(k, ""))[:70 if k == "descr" else 40] for k in ("lr_no", "descr", "qty", "amount", "rate", "runit")) for x in ls))
    raw = ("\x1f".join([_clean(d.get("lr_no", ""))] + vals)).encode("utf-8")
    co = zlib.compressobj(9, zlib.DEFLATED, -15)
    comp = co.compress(raw) + co.flush()
    sig = hmac.new(_qr_secret() + b"/bill", comp, hashlib.sha256).digest()[:6]
    return base64.urlsafe_b64encode(sig + comp).decode().rstrip("=")

def bill_from_token(tok):
    raw = base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4))
    sig, comp = raw[:6], raw[6:]
    if not hmac.compare_digest(sig, hmac.new(_qr_secret() + b"/bill", comp, hashlib.sha256).digest()[:6]):
        raise ValueError("signature galat")
    p = zlib.decompressobj(-15).decompress(comp, 20000).decode("utf-8").split("\x1f")
    d = {"lr_no": p[0]}
    b = {k: (p[i + 1] if i + 1 < len(p) else "") for i, k in enumerate(_BF)}
    b["ship_same"] = b["ship_same"] != "0"; b["sign"] = b["sign"] != "0"
    if len(p) > len(_BF) + 1 and p[len(_BF) + 1]:
        b["lines"] = [dict(zip(("lr_no", "descr", "qty", "amount", "rate", "runit"), x.split("\x1d"))) for x in p[len(_BF) + 1].split("\x1e")]
    return d, b

def bill_qr_payload(d, b):
    """APP_URL ho to bill kholne ka link, warna bill ki details ka text."""
    base = str(cfg("APP_URL")).strip().rstrip("/")
    if len(b.get("lrs") or []) > 12:   # bahut LR: chhota QR, isliye link ki jagah chhota text
        base = ""
    if base:
        if not base.startswith("http"):
            base = "https://" + base
        url = base + "/?bill=" + bill_token(d, b)
        if len(url) > 420:   # QR chhota aur aasaani se scan hone layak rahe
            url = base + "/?bill=" + bill_token(d, b, addr_max=60)
        if len(url) > 560:   # bahut saari LR: link ki jagah details ka text (QR saaf scan ho)
            base = ""
        if base:
            return url
    rate, igst, taxable, tax, grand = tax_calc(b)
    rows = [("Invoice", b.get("inv_no")), ("Date", fmt_d(b.get("inv_date"))), ("Party", b.get("buyer")),
            ("GSTIN", b.get("buyer_gstin")),
            ("LR", (lambda l: ", ".join(l) if len(l) <= 5 else f"{l[0]} ... {l[-1]} ({len(l)} LR)")(b.get("lrs") or [d.get("lr_no", "")])),
            ("Truck", b.get("vehicle") if len(b.get("lrs") or []) <= 5 else ""),
            ("Amount", "Rs " + inr(grand)), ("From", cfg("COMPANY_NAME"))]
    return "\n".join(f"{k}: {v}" for k, v in rows if v)

def _draw_qr(c, text, x, ytop, size, H):
    mat = qr_matrix(text); n = len(mat); cq = size / n
    c.setFillColorRGB(1, 1, 1); c.rect(x - 2, H - ytop - size - 2, size + 4, size + 4, stroke=0, fill=1)   # safed patti taaki scan ho
    c.setFillColorRGB(0, 0, 0)
    for r_, row_ in enumerate(mat):
        for k_, v_ in enumerate(row_):
            if v_:
                c.rect(x + k_ * cq, H - (ytop + (r_ + 1) * cq), cq + 0.1, cq + 0.1, stroke=0, fill=1)

def bill_pdf_name(d, b):
    s = re.sub(r"[^A-Za-z0-9 ._-]+", " ", f"Bill {b.get('inv_no', '')} {b.get('buyer', '')} LR {d.get('lr_no', '')}")
    return re.sub(r"\s+", "_", s.strip())[:120] + ".pdf"

def save_bill_print_cb(d, b):
    if save_bill(d, b):
        st.session_state["do_print_bill"] = True

def save_bill(d, b, auto=False):
    """Bill ko usi LR ke saath save karta hai, aur party ke details yaad rakhta hai."""
    ss = st.session_state
    if not str(b.get("inv_no", "")).strip():
        ss["bmsg"] = ("error", "Invoice No zaroori hai."); return False
    if not str(b.get("buyer", "")).strip():
        ss["bmsg"] = ("error", "Buyer (Bill to) ka naam zaroori hai."); return False
    _lr_rows.clear()
    used = bill_numbers(skip_lr=d["lr_no"])
    if _norm_no(b["inv_no"]) in used:
        ss["bmsg"] = ("error", f"Invoice No {b['inv_no']} pehle se LR {used[_norm_no(b['inv_no'])]} ke bill mein hai. Bill save nahi hua.")
        return False
    try:
        lrs = [x for x in (b.get("lrs") or [d["lr_no"]]) if x]
        prev = ((lr_get(d["lr_no"]) or {}).get("bill") or {}).get("lrs") or []
        for o in lrs[1:]:   # pakka karo ki ye LR kisi aur bill mein na ho
            od = lr_get(o) or {}
            bi = od.get("billed_in") or {}
            if od.get("bill") or (bi and _norm_no(bi.get("lr")) != _norm_no(d["lr_no"])):
                ss["bmsg"] = ("error", f"LR {o} pehle se doosre bill ({(od.get('bill') or bi).get('inv_no')}) mein hai. Bill save nahi hua.")
                return False
        nd = dict(d); nd["bill"] = b; nd["billed_in"] = None
        lr_save(nd)
        for o in lrs[1:]:
            od = lr_get(o)
            if od:
                od = dict(od); od["billed_in"] = {"inv_no": b["inv_no"], "lr": d["lr_no"]}; lr_save(od)
        for o in prev:   # bill se hatai gayi LR ka link hatao
            if o not in lrs and _norm_no(o) != _norm_no(d["lr_no"]):
                od = lr_get(o)
                if od and od.get("billed_in"):
                    od = dict(od); od["billed_in"] = None; lr_save(od)
        bill_party_save(b["buyer"], b.get("buyer_addr", ""), b.get("buyer_gstin", ""), b.get("buyer_state", ""), b.get("tax", "NONE"), branch_of(d))
        if not b.get("ship_same", True):
            old = bill_parties().get(_pkey(b.get("shipto", "")), {})
            bill_party_save(b.get("shipto", ""), b.get("ship_addr", ""), b.get("ship_gstin", ""), b.get("ship_state", ""), old.get("tax", "NONE"), branch_of(d))
        ss["bmsg"] = ("success", f"Bill {b['inv_no']} (LR {', '.join(lrs)}) save ho gaya.")
        return True
    except Exception as e:
        ss["bmsg"] = ("error", f"Bill save nahi hua: {e}")
        return False

def open_bill_cb(lr_no):
    bi = (lr_get(lr_no) or {}).get("billed_in") or {}
    if bi.get("lr"):
        lr_no = bi["lr"]   # ye LR kisi aur LR ke bill mein hai - wahi bill kholo
    st.session_state["bill_lr"] = lr_no
    st.session_state["b_for"] = None
    st.session_state["page"] = "🧾 Bill"

def bill_from_form_cb(d):
    """Naya LR page se: LR save karke uska bill kholo."""
    ss = st.session_state
    if not (_norm_no(d.get("lr_no")) in lr_numbers() and _norm_no(ss.get("edit_lr")) == _norm_no(d.get("lr_no"))):
        if not save_current(d):
            return
    open_bill_cb(d["lr_no"])

def _fill_party(prefix):
    """Party ka naam badla to uske yaad rakhe hue address/GSTIN/tax bhar do."""
    ss = st.session_state
    nm = _pkey(ss.get(f"b_{prefix}", ""))
    p = bill_parties().get(nm)
    if p:
        if p.get("name"):
            ss[f"b_{prefix}" if prefix == "buyer" else "b_shipto"] = p["name"]   # Parties list wala sahi naam
        ss[f"b_{prefix}_addr"] = full_addr(p.get("addr"), p.get("city")); ss[f"b_{prefix}_gstin"] = p.get("gstin", "")
        if p.get("state") in GST_STATES:
            ss[f"b_{prefix}_state"] = p["state"]
        if prefix == "buyer" and p.get("tax"):
            ss["b_tax"] = tax_mode(p["tax"])

def _lr_into(prefix, d, who):
    """LR mein bhare address / GSTIN / state bill mein lagao."""
    ss = st.session_state
    a = full_addr(d.get(who + "_addr"), d.get(who + "_city"))
    if a:
        ss[f"b_{prefix}_addr"] = a
    g = str(d.get(who + "_gst", "") or "").strip().upper()
    if g:
        ss[f"b_{prefix}_gstin"] = g
    code = state_of(g)[0] if state_of(g)[0] in GST_STATES else d.get(who + "_state")
    if code in GST_STATES:
        ss[f"b_{prefix}_state"] = code

def _bill_to_cb(d):
    ss = st.session_state; who = BT_WHO[ss.get("b_bill_to")]
    if who != "billto" or d.get("bill_kind") == "Other":
        ss["b_buyer"] = d.get(who, "")
        for f in ("addr", "gstin"):
            ss["b_buyer_" + f] = ""
        _fill_party("buyer"); _lr_into("buyer", d, who)

def _set_line_state(x):
    ss = st.session_state; k = str(x.get("lr_no", ""))
    ss[f"bl_d_{k}"] = str(x.get("descr", "") or ""); ss[f"bl_q_{k}"] = str(x.get("qty", "") or "")
    ss[f"bl_a_{k}"] = str(x.get("amount", "") or "")
    ss[f"bl_r_{k}"] = str(x.get("rate", "") or "")
    u = str(x.get("runit") or "").upper()
    if u not in RATE_UNITS:
        m = re.search(r"(MT|KG)\b", str(x.get("qty", "")).upper())
        u = m.group(1) if m else "FIXED"
    ss[f"bl_u_{k}"] = u

def _rate_cb(k):
    """Rate / unit / quantity badla to Amount apne aap: Quantity x Rate."""
    ss = st.session_state
    a = rate_amount(ss.get(f"bl_q_{k}"), ss.get(f"bl_r_{k}"), ss.get(f"bl_u_{k}"))
    if a is not None:
        ss[f"bl_a_{k}"] = f"{a:.2f}".rstrip("0").rstrip(".")

def _more_cb(d, byno):
    """Bill mein LR jodi/hatayi: nayi LR ki line bharo, dispatch details sab LR se."""
    ss = st.session_state
    lrs = [d["lr_no"]] + [x for x in ss.get("b_more", []) if x in byno]
    for k in lrs:
        if f"bl_d_{k}" not in ss:
            _set_line_state(lr_line(byno[k]))
    uniq = lambda vals: ", ".join(dict.fromkeys(v for v in vals if v))
    ss["b_dn"] = ss["b_disp_doc"] = ", ".join(lrs)
    ss["b_vehicle"] = uniq(byno[k].get("truck", "") for k in lrs)
    ss["b_dest"] = uniq(byno[k].get("to", "") for k in lrs)

def _load_bill_state(d):
    ss = st.session_state
    for k_ in [k_ for k_ in list(ss.keys()) if str(k_).startswith(("bl_d_", "bl_q_", "bl_a_", "bl_r_", "bl_u_", "bl_show_"))]:
        del ss[k_]   # pichhle bill ki lines saaf
    b = dict(bill_defaults(d)); b.update(d.get("bill") or {})
    comp = state_of(cfg("GSTIN"), "24")[0] or "24"
    for k in ("inv_no", "bill_to", "buyer", "shipto", "dn", "disp_doc", "through", "dest", "vehicle",
              "ref", "order", "other", "lading", "descr", "hsn", "qty", "amount", "remarks"):
        ss["b_" + k] = str(b.get(k, "") or "")
    for k, dflt in (("inv_date", dt.date.today()), ("dn_date", None)):
        try:
            ss["b_" + k] = dt.date.fromisoformat(str(b.get(k)))
        except ValueError:
            ss["b_" + k] = dflt or dt.date.today()
    ss["b_ship_same"] = bool(b.get("ship_same", True)); ss["b_sign"] = bool(b.get("sign", True))
    if ss["b_bill_to"] not in ("Consignor", "Consignee", "Doosri party"):
        ss["b_bill_to"] = "Consignor"
    for pre in ("buyer", "ship"):
        src = "buyer" if pre == "buyer" else "ship"
        ss[f"b_{pre}_addr"] = str(b.get(f"{src}_addr", "") or "")
        ss[f"b_{pre}_gstin"] = str(b.get(f"{src}_gstin", "") or "")
        ss[f"b_{pre}_state"] = b.get(f"{src}_state") if b.get(f"{src}_state") in GST_STATES else comp
    ss["b_tax"] = tax_mode(b.get("tax"))
    ls = bill_lines(d, b)
    ss["b_more"] = [str(x.get("lr_no")) for x in ls[1:] if x.get("lr_no")]
    for x in ls:
        _set_line_state(x)
    if not d.get("bill"):   # naya bill: party master se details, GSTIN LR se
        _fill_party("buyer")
        _lr_into("buyer", d, BT_WHO[ss["b_bill_to"]])
        p = bill_parties().get(_pkey(ss["b_shipto"]))
        if p:
            ss["b_ship_addr"] = full_addr(p.get("addr"), p.get("city")); ss["b_ship_gstin"] = p.get("gstin", "")
            if p.get("state") in GST_STATES:
                ss["b_ship_state"] = p["state"]
        _lr_into("ship", d, "consignee")
    ss["b_for"] = d["lr_no"]

def _gst_state_cb(prefix):
    ss = st.session_state
    g = str(ss.get(f"b_{prefix}_gstin", "")).strip().upper()
    ss[f"b_{prefix}_gstin"] = g
    code = state_of(g)[0]
    if code in GST_STATES:
        ss[f"b_{prefix}_state"] = code

def bill_page():
    ss = st.session_state
    try:
        rows = lr_all()
    except Exception as e:
        st.error(f"Saved LR nahi mil paye: {e}"); return
    if not rows:
        st.info("Pehle LR save karein, phir uska bill yahan banega."); return
    nos = [r["lr_no"] for r in rows]
    want = ss.get("bill_lr")
    if want in nos:
        ss["b_pick"] = want; ss["bill_lr"] = None
    if ss.get("b_pick") not in nos:
        ss["b_pick"] = nos[0]
    byno = {r["lr_no"]: r for r in rows}
    st.selectbox("Kis LR ka bill?", nos, key="b_pick",
                 format_func=lambda n: f"{n} | {byno[n]['consignor']} → {byno[n]['consignee']} | Rs {money(lr_total(byno[n]), '0')}"
                                       + ("  ✅ Bill: " + str(byno[n]['bill'].get('inv_no')) if byno[n].get('bill') else "")
                                       + ("  🔗 Bill: " + str(byno[n]['billed_in'].get('inv_no')) if byno[n].get('billed_in') else ""))
    d = byno[ss["b_pick"]]
    bi = d.get("billed_in") or {}
    if bi.get("lr") in byno:
        st.info(f"LR {d['lr_no']} pehle se bill {bi.get('inv_no')} mein hai (LR {bi['lr']} ke saath).")
        st.button(f"🧾 Bill {bi.get('inv_no')} kholein", type="primary", on_click=open_bill_cb, args=(bi["lr"],))
        return
    if ss.get("b_for") != d["lr_no"] or "b_inv_no" not in ss:   # doosre page se laute to bhi bill dobara bharo
        _load_bill_state(d)
    if d.get("bill"):
        st.caption(f"Is LR ka bill {d['bill'].get('inv_no')} pehle se bana hai - badlaav karke dobara save/download kar sakte hain.")
    # kai LR ka ek bill: wahi LR jinka apna bill nahi hai aur jo kisi aur bill mein nahi judi
    def _free(r):
        if r["lr_no"] == d["lr_no"] or r.get("bill") or branch_of(r) != branch_of(d):   # ek bill = ek hi branch ki LR
            return False
        bi_ = r.get("billed_in") or {}
        return not bi_ or _norm_no(bi_.get("lr")) == _norm_no(d["lr_no"])
    free = [r["lr_no"] for r in rows if _free(r)]
    ss["b_more"] = [x for x in ss.get("b_more", []) if x in free]
    st.multiselect("➕ Is bill mein aur LR jodein (ek se zyada LR ka ek bill)", free, key="b_more", on_change=_more_cb, args=(d, byno),
                   format_func=lambda n: f"{n} | {fmt_d(byno[n]['date'])} | {byno[n]['consignor']} → {byno[n]['consignee']} | Rs {money(lr_total(byno[n]), '0')}")
    lrs = [d["lr_no"]] + list(ss.get("b_more", []))
    for k in lrs:
        if f"bl_d_{k}" not in ss:
            _set_line_state(lr_line(byno[k]))

    c1, c2 = st.columns(2)
    c1.text_input("Invoice No.", key="b_inv_no")
    c2.date_input("Bill Date", key="b_inv_date", format="DD-MM-YYYY")
    used = bill_numbers(skip_lr=d["lr_no"])
    if _norm_no(ss["b_inv_no"]) in used:
        st.warning(f"⚠️ Invoice No {ss['b_inv_no']} pehle se LR {used[_norm_no(ss['b_inv_no'])]} ke bill mein hai! Doosra number daalein.")

    st.markdown("**Buyer (Bill to)**")
    st.radio("Bill kiske naam?", ["Consignor", "Consignee", "Doosri party"], key="b_bill_to", horizontal=True, format_func=BT_LABEL.get,
             on_change=_bill_to_cb, args=(d,))
    st.text_input("Party ka naam", key="b_buyer", on_change=_fill_party, args=("buyer",))
    st.text_area("Address", key="b_buyer_addr", height=80, placeholder="Address (har line alag)")
    g1, g2 = st.columns(2)
    g1.text_input("GSTIN", key="b_buyer_gstin", on_change=_gst_state_cb, args=("buyer",))
    g2.selectbox("State", list(GST_STATES), key="b_buyer_state", format_func=lambda k: f"{GST_STATES[k]} ({k})")

    st.checkbox("Ship to (jise maal jaana hai) bhi yahi party hai", key="b_ship_same")
    if not ss["b_ship_same"]:
        st.markdown("**Consignee (Ship to)**")
        st.text_input("Ship to - naam", key="b_shipto", on_change=_fill_party, args=("ship",))
        st.text_area("Ship to - address", key="b_ship_addr", height=80)
        s1, s2 = st.columns(2)
        s1.text_input("Ship to - GSTIN", key="b_ship_gstin", on_change=_gst_state_cb, args=("ship",))
        s2.selectbox("Ship to - State", list(GST_STATES), key="b_ship_state", format_func=lambda k: f"{GST_STATES[k]} ({k})")

    st.markdown(f"**Bill ki lines** ({len(lrs)} LR)")
    for i, k in enumerate(lrs):
        if f"bl_u_{k}" not in ss:
            ss[f"bl_u_{k}"] = "FIXED"
        l0, l2, l4, l5, l3 = st.columns([1.1, 1.2, 1.1, 1.1, 1.3])
        l0.text_input("LR No.", value=k, disabled=True, key=f"bl_show_{k}")
        l2.text_input("Quantity", key=f"bl_q_{k}", on_change=_rate_cb, args=(k,))
        l4.text_input("Rate Rs.", key=f"bl_r_{k}", on_change=_rate_cb, args=(k,), placeholder="jaise 850",
                      help="Rate daalte hi Amount apne aap ban jaata hai (Quantity x Rate). Amount haath se bhi badal sakte hain.")
        l5.selectbox("Rate kis par", list(RATE_UNITS), key=f"bl_u_{k}", format_func=RATE_UNITS.get, on_change=_rate_cb, args=(k,))
        l3.text_input("Amount Rs.", key=f"bl_a_{k}")
        st.text_area(f"Description (LR {k})", key=f"bl_d_{k}", height=72)
    st.text_input("HSN/SAC", key="b_hsn")
    st.text_input("Remarks (bill par chhapega, na ho to khaali)", key="b_remarks")
    st.radio("GST", list(TAX_OPTS), key="b_tax", format_func=lambda k: TAX_OPTS[k], horizontal=True,
             help="GST: bill par RCM 5% ki tax table chhapegi (total mein nahi judta). Non GST: tax ka kuch nahi chhapega.")

    with st.expander("Dispatch details (LR se apne aap bhare hain)"):
        e1, e2 = st.columns(2)
        e1.text_input("Delivery Note", key="b_dn"); e2.date_input("Delivery Note Date", key="b_dn_date", format="DD-MM-YYYY")
        e1.text_input("Dispatch Doc No.", key="b_disp_doc"); e2.text_input("Dispatched through", key="b_through")
        e1.text_input("Destination", key="b_dest"); e2.text_input("Motor Vehicle No.", key="b_vehicle")
        e1.text_input("Reference No. & Date", key="b_ref"); e2.text_input("Other References", key="b_other")
        e1.text_input("Buyer's Order No.", key="b_order"); e2.text_input("Bill of Lading/LR-RR No.", key="b_lading")
    st.checkbox("✍️ Digital signature lagayein", key="b_sign")

    b = {k: ss["b_" + k] for k in ("inv_no", "bill_to", "buyer", "buyer_addr", "buyer_gstin", "buyer_state", "ship_same",
                                    "shipto", "ship_addr", "ship_gstin", "ship_state", "dn", "disp_doc", "through", "dest",
                                    "vehicle", "ref", "order", "other", "lading", "hsn", "tax", "sign", "remarks")}
    b["lines"] = [{"lr_no": k, "descr": re.sub(r"\s*\n\s*", " ", str(ss.get(f"bl_d_{k}", ""))).strip(), "qty": str(ss.get(f"bl_q_{k}", "")).strip(),
                   "rate": str(ss.get(f"bl_r_{k}", "")).strip(), "runit": ss.get(f"bl_u_{k}", "FIXED"),
                   "amount": str(ss.get(f"bl_a_{k}", "")).strip()} for k in lrs]
    b["rate"], b["runit"] = b["lines"][0]["rate"], b["lines"][0]["runit"]
    b["lrs"] = lrs
    b["descr"] = b["lines"][0]["descr"]
    b["qty"] = b["lines"][0]["qty"] if len(lrs) == 1 else qty_total(b["lines"])
    tot_ = round(sum(num(x["amount"]) for x in b["lines"]), 2)
    b["amount"] = f"{tot_:g}" if tot_ else ""
    b["inv_no"] = str(b["inv_no"]).strip()
    b["inv_date"] = str(ss["b_inv_date"]); b["dn_date"] = str(ss["b_dn_date"])
    rate, igst, taxable, tax, grand = tax_calc(b)
    msg = f"**Taxable: Rs {inr(taxable)}**"
    if b["tax"] != "NONE":
        msg += f"  |  {'IGST' if igst else 'CGST+SGST'} {rate:g}%: Rs {inr(tax)}" + ("  (RCM - total mein nahi juda)" if b["tax"].startswith("RCM") else "")
    st.write(msg + f"  |  **Bill Total: Rs {inr(grand)}**")

    pdf = make_bill_pdf(d, b)
    k1, k2 = st.columns(2)
    k1.button("💾 Save + 🧾 Bill PDF", use_container_width=True, type="primary", key='dfr2159', on_click=_defer_cb, args=('dfr2159',))
    _run_defer('dfr2159', save_bill, (d, b, True), dl=(pdf, bill_pdf_name(d, b)))
    k2.button("💾 Save + 🖨️ Print", use_container_width=True, key='dfr2161', on_click=_defer_cb, args=('dfr2161',))
    _run_defer('dfr2161', save_bill_print_cb, (d, b))
    if ss.pop("do_print_bill", False):
        st.caption("Bill save ho gaya. Print window na khule (mobile par) to ye button dabayein:")
        print_button(pdf, "🖨️ Bill Print karein", "pbill", auto=True)
    if "bmsg" in ss:
        kind, txt = ss.pop("bmsg")
        getattr(st, kind)(txt)
    with st.expander("👁️ Bill ka preview"):
        try:
            st.image(pdf_to_png(pdf), use_container_width=True)
        except Exception as e:
            st.caption(f"Preview nahi bana: {e}")



# ---------- PARTIES: naam, GSTIN, address ek baar - LR aur Bill dono mein apne aap ----------
def _pt_load_cb():
    ss = st.session_state
    k = ss.get("pt_pick")
    p = bill_parties().get(k) if k and k != "__new__" else None
    ss["pt_name"] = (p or {}).get("name", ""); ss["pt_gstin"] = (p or {}).get("gstin", "")
    ss["pt_mob"] = (p or {}).get("mob", ""); ss["pt_mob2"] = (p or {}).get("mob2", ""); ss["pt_city"] = (p or {}).get("city", "")
    sh, own = (_share_set(p["share"]), True) if p and isinstance(p.get("share"), list) else (share_company(), False)
    ss["pt_rule"] = "client" if own else "company"
    for x in SHARE_K:
        ss["pt_sh_" + x] = x in sh
    ss["pt_ctype"] = (p or {}).get("ctype", "") if (p or {}).get("ctype") in CTYPES else ""
    ss["pt_state"] = (p or {}).get("state", "") if (p or {}).get("state") in GST_STATES else ""
    ss["pt_addr"] = (p or {}).get("addr", ""); ss["pt_tax"] = tax_mode((p or {}).get("tax"))

def _pt_save_cb():
    ss = st.session_state
    nm = str(ss.get("pt_name", "")).strip()
    g = re.sub(r"\s+", "", str(ss.get("pt_gstin", ""))).upper()
    if not nm:
        ss["ptmsg"] = ("error", "Party ka naam zaroori hai."); return
    if g and not GSTIN_RE.match(g):
        ss["ptmsg"] = ("error", f"GSTIN {g} sahi nahi lag raha (15 akshar, jaise 24ABCDE1234F1Z5)."); return
    old = ss.get("pt_pick")
    try:
        for c in party_codes(old if old and old != "__new__" else _pkey(nm)):
            p = parties_of(c, True)
            rec = dict(p.get(old) or p.get(_pkey(nm)) or {})
            if old and old not in ("__new__", _pkey(nm)):   # naam badla
                p.pop(old, None)
            code = state_of(g)[0]
            rec.update(name=nm, addr=str(ss.get("pt_addr", "")).strip(), gstin=g, tax=ss.get("pt_tax", "NONE"), mob=str(ss.get("pt_mob", "")).strip(),
                       mob2=str(ss.get("pt_mob2", "")).strip(), city=str(ss.get("pt_city", "")).strip(), ctype=ss.get("pt_ctype", ""), state=code if code in GST_STATES else ss.get("pt_state", ""))
            if ss.get("pt_rule") == "client":
                rec["share"] = [x for x in SHARE_K if ss.get("pt_sh_" + x)]
            else:   # company ka niyam: baad mein niyam badle to is client par bhi badlega
                rec.pop("share", None)
            p[_pkey(nm)] = rec
            parties_put(c, p)
        ss["ptmsg"] = ("success", f"Party '{nm}' save ho gayi. Ab LR aur Bill mein iska mobile, address aur GSTIN apne aap aayega.")
        ss["pt_pick"] = _pkey(nm)
    except Exception as e:
        ss["ptmsg"] = ("error", f"Save nahi hua: {e}")


def parties_page():
    import pandas as pd
    ss = st.session_state
    st.subheader("🏢 Parties (Sender / Receiver / Bill wali party)")
    st.caption("Party ka naam, GSTIN aur address yahan ek baar daalein. LR form mein naam chunte hi mobile, address, city, GSTIN sab apne aap aa jaata hai, aur Bill mein bhi. "
               "LR ya Bill save karne par bhi party yahan apne aap jud jaati hai.")
    try:
        parties = bill_parties()
    except Exception as e:
        st.error(f"Parties nahi mil payi: {e}"); return
    keys = sorted(parties, key=lambda k: parties[k].get("name", k))
    q = st.text_input("🔍 Party dhoondhein", key="pt_q").strip().lower()
    shown = [k for k in keys if not q or q in (" ".join(str(parties[k].get(z, "")) for z in ("name", "gstin", "mob", "mob2", "city"))).lower()]
    if shown:
        pick_table(pd.DataFrame([{"Party": parties[k].get("name", k), "Mobile": parties[k].get("mob", ""), "City": parties[k].get("city", ""), "Client": client_type(k, parties), "Consignment Report": "Client ki apni" if share_client(k, parties)[1] else "Company ka niyam",
                                    "Report mein amount": "Haan" if "amount" in share_client(k, parties)[0] else "Nahi", "GSTIN": parties[k].get("gstin", ""),
                                    "State": GST_STATES.get(parties[k].get("state", ""), ""),
                                    "Address": str(parties[k].get("addr", "")).replace("\n", ", "),
                                    "Bill GST": TAX_OPTS.get(tax_mode(parties[k].get("tax")), "")} for k in shown]), [A_party(k) for k in shown], "tb1")
        st.caption(CLICK)
    st.write(f"**{len(keys)} party**")
    opts = ["__new__"] + keys
    if ss.get("pt_pick") not in opts:
        ss["pt_pick"] = "__new__"; _pt_load_cb()
    for k_ in ("pt_name", "pt_gstin", "pt_addr", "pt_mob", "pt_mob2", "pt_city", "pt_state", "pt_ctype"):
        ss.setdefault(k_, "")
    ss.setdefault("pt_tax", "NONE")
    if "pt_rule" not in ss:
        _pt_load_cb()
    st.selectbox("Nayi party jodein ya purani badlein", opts, key="pt_pick", on_change=_pt_load_cb,
                 format_func=lambda k: "➕ Nayi party" if k == "__new__" else f"✏️ {parties[k].get('name', k)}")
    with st.form("pt_form"):
        a, b = st.columns(2)
        a.text_input("Party ka naam", key="pt_name")
        b.text_input("GSTIN", key="pt_gstin", placeholder="na ho to khaali")
        a.text_input("Mobile", key="pt_mob"); b.text_input("Mobile 2", key="pt_mob2")
        st.text_area("Address", key="pt_addr", height=80)
        a, b = st.columns(2)
        a.text_input("City", key="pt_city")
        b.selectbox("State (GSTIN ho to apne aap)", [""] + list(GST_STATES), key="pt_state", format_func=lambda k: GST_STATES.get(k, "-"))
        st.radio("Client", [""] + CTYPES, key="pt_ctype", horizontal=True, format_func=lambda k: k or "Apne aap (GST ho to Corporate)")
        st.radio("Bill mein GST", list(TAX_OPTS), key="pt_tax", format_func=lambda k: TAX_OPTS[k], horizontal=True)
        st.markdown("**📋 Consignment Report mein is client ko kya dikhana hai?**")
        st.radio("Kiske hisaab se?", ["company", "client"], key="pt_rule", format_func={"company": "Hamara details sharing protocol (Company Details page)", "client": "Client ki zaroorat (neeche ke tick)"}.get)
        for i in range(0, len(SHARE), 3):
            for col_, (x, t) in zip(st.columns(3), SHARE[i:i + 3]):
                col_.checkbox(t, key="pt_sh_" + x)
        st.caption("Tick tabhi lagenge jab upar 'Client ki zaroorat' chuna ho. RGP number, date, From aur To hamesha dikhte hain.")
        st.form_submit_button("💾 Party save karein", type="primary", use_container_width=True, on_click=_pt_save_cb)
    if ss.get("pt_pick") not in (None, "__new__"):
        delete_ui("party", ss["pt_pick"], f"Party {parties[ss['pt_pick']].get('name', '')}")
    if "ptmsg" in ss:
        kind, txt = ss.pop("ptmsg"); getattr(st, kind)(txt)

# ---------- LR REGISTER (form se entry + software ki LR -> professional Excel) ----------
REG_KEY = "__LR_REGISTER__"

def reg_manual():
    try:
        return json.loads(kv_get(REG_KEY) or "[]")
    except Exception:
        return []

def reg_manual_save(rows):
    kv_set(REG_KEY, json.dumps(rows, ensure_ascii=False))

def reg_rows(include_saved=True):
    """Register ki saari lines: haath se jodi hui + software mein bani LR (ek LR do baar nahi)."""
    out, seen = [], set()
    if include_saved:
        try:
            for x in lr_all():
                out.append({"date": str(x.get("date", "")), "lr_no": x["lr_no"], "consignor": x.get("consignor", ""),
                            "consignee": x.get("consignee", ""), "frm": x.get("frm", ""), "to": x.get("to", ""),
                            "truck": x.get("truck", ""), "src": "Software"})
                seen.add(_norm_no(x["lr_no"]))
        except Exception:
            pass
    for i, m in enumerate(reg_manual()):
        if _norm_no(m.get("lr_no")) in seen or (cur_scope() and branch_of(m) != cur_scope()):
            continue
        out.append(dict(m, src="Form", idx=i)); seen.add(_norm_no(m.get("lr_no")))
    def k(r):
        try:
            return (dt.date.fromisoformat(r["date"]), r["lr_no"])
        except ValueError:
            return (dt.date.max, r["lr_no"])
    return sorted(out, key=k)

def _xl_wrap_row(ws, r, cols_widths, base=18):
    """Lambe naam (jaise ek se zyada Consignor) agli line mein aa jaayein: wrap + row ki oonchai badhao."""
    import textwrap
    from openpyxl.styles import Alignment
    lines = 1
    for col, w in cols_widths:
        c = ws.cell(r, col)
        txt = str(c.value or "")
        if not txt:
            continue
        c.alignment = Alignment(horizontal=c.alignment.horizontal, vertical="center", wrap_text=True, indent=c.alignment.indent)
        cpl = max(4, int(w * 1.05) - 2)   # Arial 10 mein lagbhag itne akshar ek line mein
        n = sum(max(1, len(textwrap.wrap(part, cpl))) for part in txt.split("\n"))
        lines = max(lines, n)
    ws.row_dimensions[r].height = max(base, 13.5 * lines + 4)

def reg_xlsx(rows, period=""):
    """LR Register ki professional Excel (company naam, address, GSTIN ke saath)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.worksheet.datavalidation import DataValidation
    ORANGE, BLUE, BAND = "8E3B2A", "1B5E3A", "F7F9FC"
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    wb = Workbook(); ws = wb.active; ws.title = "LR Register"
    HEADS = ["SN", "Date", "RGP No", "Sender (Consignor)", "Receiver (Consignee)", "From", "To", "Truck Number"]
    KEYS_ = [None, "date", "lr_no", "consignor", "consignee", "frm", "to", "truck"]
    COLS = "ABCDEFGH"; LC = COLS[len(HEADS) - 1]; CENTER = (1, 2, 3, 8)
    for col, w in zip(COLS, (6, 12, 12, 32, 32, 16, 16, 15)):
        ws.column_dimensions[col].width = w
    def band(row, text, size, color, bold=True, fill=None, h=None):
        ws.merge_cells(f"A{row}:{LC}{row}"); c = ws[f"A{row}"]; c.value = text
        c.font = F(size=size, bold=bold, color=color); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        if fill:
            for col in COLS:
                ws[f"{col}{row}"].fill = PatternFill("solid", fgColor=fill)
        if h:
            ws.row_dimensions[row].height = h
    band(1, cfg("COMPANY_NAME", "Transport Company").upper(), 18, ORANGE, h=30)
    band(2, cfg("COMPANY_ADDRESS").replace("\n", ", "), 10, "333333", bold=False, h=16)
    info = [x for x in (f"GSTIN: {cfg('GSTIN')}" if cfg("GSTIN") else "", f"Mob: {cfg('MOBILES')}" if cfg("MOBILES") else "", cfg("EMAIL")) if x]
    band(3, "     |     ".join(info), 9.5, "333333", bold=False, h=16)
    band(4, "LR REGISTER" + (f"   ({period})" if period else ""), 13, "FFFFFF", fill=BLUE, h=24)
    ws.row_dimensions[5].height = 6
    HDR, FIRST = 6, 7
    for i, h in enumerate(HEADS):
        c = ws.cell(HDR, i + 1, h)
        c.font = F(size=10.5, bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor=ORANGE)
        c.alignment = Alignment(horizontal="center", vertical="center"); c.border = box
    ws.row_dimensions[HDR].height = 22
    extra = 50   # aage haath se likhne ke liye khaali lines
    LAST = FIRST + len(rows) + extra - 1
    for n in range(len(rows) + extra):
        r = FIRST + n
        if n < len(rows):
            x = rows[n]
            ws.cell(r, 1, n + 1)
            try:
                ws.cell(r, 2, dt.date.fromisoformat(str(x.get("date"))))
            except ValueError:
                ws.cell(r, 2, str(x.get("date") or ""))
            for col in range(3, len(HEADS) + 1):
                ws.cell(r, col, str(x.get(KEYS_[col - 1]) or ""))
        else:
            ws.cell(r, 1, f'=IF(C{r}="","",MAX($A${FIRST}:A{r - 1})+1)')
        for col in range(1, len(HEADS) + 1):
            c = ws.cell(r, col); c.border = box; c.font = F(size=10)
            c.alignment = Alignment(horizontal="center" if col in CENTER else "left", vertical="center", indent=0 if col in CENTER else 1)
            if n % 2:
                c.fill = PatternFill("solid", fgColor=BAND)
            if col >= 3:
                c.number_format = "@"
        ws.cell(r, 2).number_format = "dd-mm-yyyy"
        ws.row_dimensions[r].height = 18
        if n < len(rows):
            _xl_wrap_row(ws, r, [(4, 32), (5, 32), (6, 16), (7, 16), (8, 15)])
    dv = DataValidation(type="date", operator="greaterThan", formula1="DATE(2000,1,1)", allow_blank=True, showErrorMessage=True,
                        errorTitle="Date galat hai", error="Date dd-mm-yyyy mein likhein, jaise 10-12-2026")
    ws.add_data_validation(dv); dv.add(f"B{FIRST}:B{LAST}")
    ws.freeze_panes = f"A{FIRST}"; ws.auto_filter.ref = f"A{HDR}:{LC}{LAST}"
    ws.print_title_rows = f"{HDR}:{HDR}"; ws.print_area = f"A1:{LC}{LAST}"
    ws.page_setup.orientation = "landscape"; ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0; ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = ws.page_margins.right = 0.4; ws.page_margins.top = 0.5; ws.page_margins.bottom = 0.6
    ws.oddFooter.center.text = "Page &P of &N"; ws.oddFooter.right.text = cfg("COMPANY_NAME"); ws.oddFooter.right.size = 8
    ws.sheet_view.showGridLines = False
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def _reg_add_cb():
    ss = st.session_state
    no = str(ss.get("rg_lr", "")).strip()
    if not no:
        ss["rgmsg"] = ("error", "RGP / LR Number zaroori hai."); return
    if not (str(ss.get("rg_cnor", "")).strip() or str(ss.get("rg_cnee", "")).strip()):
        ss["rgmsg"] = ("error", "Sender ya Receiver ka naam daalein."); return
    if any(_norm_no(r["lr_no"]) == _norm_no(no) and (ss.get("rg_edit") is None or r.get("idx") != ss["rg_edit"]) for r in reg_rows(True)):
        ss["rgmsg"] = ("error", f"LR {no} pehle se register mein hai. Dobara nahi joda."); return
    rows = reg_manual()
    _reg_put(rows, {"date": str(ss["rg_date"]), "lr_no": no, "consignor": str(ss.get("rg_cnor", "")).strip(),
                 "consignee": str(ss.get("rg_cnee", "")).strip(), "frm": str(ss.get("rg_frm", "")).strip(),
                 "to": str(ss.get("rg_place_to", "")).strip(), "truck": str(ss.get("rg_truck", "")).strip().upper(), "br": my_branch()})
    try:
        reg_manual_save(rows)
        ss["rgmsg"] = ("success", f"LR {no} " + ("badal di gayi." if ss.get("rg_edit") is not None else "register mein jud gayi."))
        ss["rg_edit"] = None
        for k in ("rg_lr", "rg_cnor", "rg_cnee", "rg_frm", "rg_place_to", "rg_truck"):
            ss[k] = ""
    except Exception as e:
        ss["rgmsg"] = ("error", f"Save nahi hua: {e}")


def register_page():
    ss = st.session_state
    st.subheader("📒 LR Register")
    st.caption("Software mein bani LR apne aap register mein aati hain. Bahar (haath se) bani LR neeche form se jodein.")
    ss.setdefault("rg_date", dt.date.today())
    with st.form("rg_form"):
        a, b = st.columns(2)
        a.date_input("Date", key="rg_date", format="DD-MM-YYYY")
        b.text_input("RGP / LR Number", key="rg_lr")
        a.text_input("Sender (Consignor)", key="rg_cnor")
        b.text_input("Receiver (Consignee)", key="rg_cnee")
        a.text_input("From", key="rg_frm")
        b.text_input("To", key="rg_place_to")
        a.text_input("Truck Number", key="rg_truck")
        st.form_submit_button("💾 Badlav save karein" if ss.get("rg_edit") is not None else "➕ Register mein jodein", type="primary", use_container_width=True, on_click=_reg_add_cb)
    if "rgmsg" in ss:
        kind, txt = ss.pop("rgmsg"); getattr(st, kind)(txt)

    rows_all = reg_rows(st.checkbox("Software mein bani LR bhi register mein dikhayein", value=True, key="rg_inc"))
    dates = []
    for r in rows_all:
        try:
            dates.append(dt.date.fromisoformat(r["date"]))
        except ValueError:
            pass
    f1, f2 = st.columns(2)
    d_from = f1.date_input("Kab se", value=min(dates) if dates else dt.date.today(), format="DD-MM-YYYY", key="rg_from")
    d_to = f2.date_input("Kab tak", value=max(dates + [dt.date.today()]), format="DD-MM-YYYY", key="rg_to")
    def inrange(r):
        try:
            return d_from <= dt.date.fromisoformat(r["date"]) <= d_to
        except ValueError:
            return True
    rows = [r for r in rows_all if inrange(r)]
    st.write(f"**{len(rows)} LR**  ({d_from.strftime('%d-%m-%Y')} se {d_to.strftime('%d-%m-%Y')})")
    if rows:
        import pandas as pd
        pick_table(pd.DataFrame([{"SN": i + 1, "Date": fmt_d(r["date"]), "RGP No": r["lr_no"], "Sender": r["consignor"],
                                    "Receiver": r["consignee"], "From": r.get("frm", ""), "To": r.get("to", ""),
                                    "Truck Number": r["truck"], "Kahan se": r["src"]}
                                   for i, r in enumerate(rows)]), A_regs(rows), "tb2")
        st.caption(CLICK)
    period = f"{d_from.strftime('%d-%m-%Y')} to {d_to.strftime('%d-%m-%Y')}" if rows else ""
    st.download_button("📥 Excel Register download karein", reg_xlsx(rows, period),
                       file_name=f"LR_Register_{d_from.strftime('%d-%m-%Y')}_to_{d_to.strftime('%d-%m-%Y')}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       type="primary", use_container_width=True)
    rk_reg_pdf(rows, period)

def _bill_table(df, acts):
    """List: line par click karke bill chunein; aakhri mein Edit / Delete."""
    st.caption("👇 List mein kisi bhi bill ki line par click karein, neeche uske Edit / PDF / Print button aa jayenge.")
    return sel_table(df, acts, "sb_table")


def _bill_pick_ui(shown, sel):
    """List click ya Bill number se ek bill chunein; kuch na chuna ho to None."""
    _click_wins(sel, "sb_jump", "_sb_last")
    j1, _j2 = st.columns([3, 1])
    jn = j1.text_input("Ya Bill number likhein", key="sb_jump", placeholder="Bill number").strip().upper()
    if jn:
        hit = [i for i, r in enumerate(shown) if str((r.get("bill") or {}).get("inv_no", "")).strip().upper() == jn]
        if not hit:
            j1.caption("Ye Bill number list mein nahi mila.")
            return None
        pick = hit[0]
    elif sel and sel[0] < len(shown):
        pick = sel[0]
    else:
        st.info("Upar list mein bill par click karein (ya Bill number likhein).")
        return None
    r_ = shown[pick]; b_ = r_.get("bill") or {}
    st.markdown(f"**Chuna gaya Bill: {b_.get('inv_no', '')}** | {b_.get('buyer', '')} | LR {r_.get('lr_no', '')}")
    return pick


def saved_bills_page():
    ss = st.session_state
    st.subheader("🗂️ Saved Bills")
    try:
        rows = [r for r in lr_all() if (r.get("bill") or {}).get("inv_no")]
    except Exception as e:
        st.error(f"Bills nahi mil paye: {e}"); return
    if not rows:
        st.info("Abhi koi bill save nahi hua. LR ka bill '🧾 Bill' section se banayein."); return
    def bdate(r):
        try:
            return dt.date.fromisoformat(str(r["bill"].get("inv_date")))
        except ValueError:
            return None
    q = st.text_input("🔍 Dhoondhein (Invoice No / Party / GSTIN / LR No / Truck)", key="sb_q").strip().lower()
    ds = [x for x in (bdate(r) for r in rows) if x]
    f1, f2 = st.columns(2)
    d_from = f1.date_input("Kab se", value=min(ds) if ds else dt.date.today(), format="DD-MM-YYYY", key="sb_from")
    d_to = f2.date_input("Kab tak", value=max(ds + [dt.date.today()]), format="DD-MM-YYYY", key="sb_to")
    def keep(r):
        b = r["bill"]; dd = bdate(r)
        if dd and not (d_from <= dd <= d_to):
            return False
        hay = " ".join(str(x) for x in (b.get("inv_no"), b.get("buyer"), b.get("buyer_gstin"), r["lr_no"], " ".join(b.get("lrs") or []), b.get("vehicle"), r.get("truck"))).lower()
        return q in hay if q else True
    shown = sorted([r for r in rows if keep(r)], key=lambda r: (bdate(r) or dt.date.min, str(r["bill"].get("inv_no"))), reverse=True)
    tot_t = tot_g = 0.0
    table = []
    for r in shown:
        b = r["bill"]; rate, igst, taxable, tax, grand = tax_calc(b)
        tot_t += taxable; tot_g += grand
        table.append({"Invoice No": b.get("inv_no"), "Date": fmt_d(b.get("inv_date")), "LR No": ", ".join(b.get("lrs") or [r["lr_no"]]),
                      "Party (Bill to)": b.get("buyer"), "GSTIN": b.get("buyer_gstin", ""),
                      "GST": TAX_OPTS.get(tax_mode(b.get("tax")), ""), "Amount": inr(taxable),
                      "Tax (RCM)": inr(tax) if tax else "", "Bill Total": inr(grand)})
    st.write(f"**{len(shown)} bill**  |  Amount: Rs {inr(tot_t)}  |  Bill Total: Rs {inr(tot_g)}")
    if not shown:
        st.info("In filters mein koi bill nahi mila."); return
    import pandas as pd
    _sel = _bill_table(pd.DataFrame(table), [A_bill(r) for r in shown])
    idx = _bill_pick_ui(shown, _sel)
    if idx is None:
        return
    r = shown[idx]; b = r["bill"]
    try:
        pdf = make_bill_pdf(r, b)
    except Exception as e:
        st.error(f"Bill PDF nahi bani: {e}"); return
    c1, c2 = st.columns(2)
    c1.button("✏️ Bill kholein / badlein", type="primary", use_container_width=True, on_click=open_bill_cb, args=(r["lr_no"],))
    c2.download_button("📄 Bill PDF download", pdf, file_name=bill_pdf_name(r, b), mime="application/pdf", use_container_width=True)
    delete_ui("bill", r["lr_no"], f"Bill {b.get('inv_no', '')}", "Sirf bill hatega, LR saved rahenge.")
    p1, p2 = st.columns(2)
    with p1:
        print_button(pdf, f"🖨️ Bill {b.get('inv_no', '')} Print", "sbp")
    with p2:
        try:
            print_button(make_pdf(r), f"🖨️ LR {r['lr_no']} Print", "sbl")
        except Exception:
            pass
    with st.expander("👁️ Bill ka preview"):
        try:
            st.image(pdf_to_png(pdf), use_container_width=True)
        except Exception as e:
            st.caption(f"Preview nahi bana: {e}")

# ---------- REPORTS: din-wise / mahine-wise LR report (screen + Excel) ----------
def _lr_date(r):
    try:
        return dt.date.fromisoformat(str(r.get("date")))
    except ValueError:
        return None

def report_data(d_from, d_to):
    rows = []
    for r in lr_all():
        dd = _lr_date(r)
        if dd and d_from <= dd <= d_to:
            rows.append(r)
    return sorted(rows, key=lambda r: (_lr_date(r), str(r["lr_no"])))

def _months(d_from, d_to):
    out, y, m = [], d_from.year, d_from.month
    while (y, m) <= (d_to.year, d_to.month):
        out.append(dt.date(y, m, 1)); m += 1
        if m == 13:
            y, m = y + 1, 1
    return out

def report_xlsx(rows, d_from, d_to):
    """3 sheet: Day-wise, Month-wise (dono formulas se LR Details par), aur LR Details."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    ORANGE, BLUE, BAND, TOT = "8E3B2A", "1B5E3A", "F7F9FC", "F6E3DE"
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    MONEY = '#,##0.00;-#,##0.00;"-"'; CNT = '0;-0;"-"'
    period = f"{d_from.strftime('%d-%m-%Y')} to {d_to.strftime('%d-%m-%Y')}"
    wb = Workbook()

    def header(ws, title, ncol, widths):
        cols = [chr(65 + i) for i in range(ncol)]; lc = cols[-1]
        for col, w in zip(cols, widths):
            ws.column_dimensions[col].width = w
        def band(row, text, size, color, bold=True, fill=None, h=None):
            ws.merge_cells(f"A{row}:{lc}{row}"); c = ws[f"A{row}"]; c.value = text
            c.font = F(size=size, bold=bold, color=color); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            if fill:
                for col in cols:
                    ws[f"{col}{row}"].fill = PatternFill("solid", fgColor=fill)
            if h:
                ws.row_dimensions[row].height = h
        band(1, cfg("COMPANY_NAME", "Transport Company").upper(), 16, ORANGE, h=26)
        band(2, cfg("COMPANY_ADDRESS").replace("\n", ", "), 9.5, "333333", bold=False, h=15)
        info = [x for x in (f"GSTIN: {cfg('GSTIN')}" if cfg("GSTIN") else "", f"Mob: {cfg('MOBILES')}" if cfg("MOBILES") else "") if x]
        band(3, "     |     ".join(info), 9, "333333", bold=False, h=15)
        band(4, f"{title}   ({period})", 12.5, "FFFFFF", fill=BLUE, h=22)
        ws.row_dimensions[5].height = 6
        ws.sheet_view.showGridLines = False
        ws.page_setup.paperSize = ws.PAPERSIZE_A4; ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.print_options.horizontalCentered = True
        ws.page_margins.left = ws.page_margins.right = 0.4
        ws.oddFooter.center.text = "Page &P of &N"; ws.oddFooter.right.text = cfg("COMPANY_NAME"); ws.oddFooter.right.size = 8
        return cols

    def head_row(ws, heads, r=6):
        for i, h in enumerate(heads):
            c = ws.cell(r, i + 1, h); c.font = F(size=10, bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=ORANGE); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); c.border = box
        ws.row_dimensions[r].height = 30

    def style_row(ws, r, n, ncol, center=(), fmt=None, total=False):
        for col in range(1, ncol + 1):
            c = ws.cell(r, col); c.border = box; c.font = F(size=10, bold=total)
            c.alignment = Alignment(horizontal="center" if col in center else ("right" if fmt and col in fmt else "left"), vertical="center", indent=0 if (col in center or (fmt and col in fmt)) else 1)
            if total:
                c.fill = PatternFill("solid", fgColor=TOT)
            elif n % 2:
                c.fill = PatternFill("solid", fgColor=BAND)
            if fmt and col in fmt:
                c.number_format = fmt[col]

    # ---- LR Details (pehle bana lete hain, baaki sheet isse formulas lete hain) ----
    det = wb.active; det.title = "LR Details"
    wd = header(det, "LR DETAILS", 13, (6, 11, 11, 26, 26, 13, 13, 13, 11, 10, 13, 13, 13))
    head_row(det, ["SN", "Date", "RGP No", "Sender", "Receiver", "From", "To", "Truck No.", "Weight", "Payment",
                   "Total (Rs)", "Received (Rs)", "Balance (Rs)"])
    FIRST = 7
    for n, r in enumerate(rows):
        i = FIRST + n
        vals = [n + 1, _lr_date(r), str(r["lr_no"]), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""),
                r.get("truck", ""), wtxt(r), r.get("ftype", ""), lr_total(r), lr_received(r)]
        for col, v in enumerate(vals, 1):
            det.cell(i, col, v)
        det.cell(i, 13, f"=K{i}-L{i}")
        style_row(det, i, n, 13, center=(1, 2, 3, 8, 10), fmt={11: MONEY, 12: MONEY, 13: MONEY})
        det.cell(i, 2).number_format = "dd-mm-yyyy"
        _xl_wrap_row(det, i, [(4, 26), (5, 26), (6, 13), (7, 13), (8, 13), (9, 11)])
    last = FIRST + max(len(rows), 1) - 1
    tr = last + 1
    det.cell(tr, 1, "Total"); det.merge_cells(f"A{tr}:J{tr}")
    for col, L in ((11, "K"), (12, "L"), (13, "M")):
        det.cell(tr, col, f"=SUM({L}{FIRST}:{L}{last})")
    style_row(det, tr, 0, 13, center=(1,), fmt={11: MONEY, 12: MONEY, 13: MONEY}, total=True)
    det.freeze_panes = f"A{FIRST}"; det.auto_filter.ref = f"A6:M{last}"; det.print_title_rows = "6:6"
    det.page_setup.orientation = "landscape"
    RNG = lambda col: f"'LR Details'!${col}${FIRST}:${col}${last}"

    # ---- Day-wise ----
    dw = wb.create_sheet("Day-wise", 0)
    header(dw, "DAY-WISE LR REPORT", 7, (6, 13, 12, 10, 16, 16, 16))
    head_row(dw, ["SN", "Date", "Day", "No. of LR", "Total (Rs)", "Received (Rs)", "Balance (Rs)"])
    days = [d_from + dt.timedelta(days=k) for k in range((d_to - d_from).days + 1)]
    for n, day in enumerate(days):
        i = FIRST + n
        dw.cell(i, 1, n + 1); dw.cell(i, 2, day); dw.cell(i, 3, day.strftime("%A"))
        dw.cell(i, 4, f"=COUNTIFS({RNG('B')},B{i})")
        dw.cell(i, 5, f"=SUMIFS({RNG('K')},{RNG('B')},B{i})")
        dw.cell(i, 6, f"=SUMIFS({RNG('L')},{RNG('B')},B{i})")
        dw.cell(i, 7, f"=E{i}-F{i}")
        style_row(dw, i, n, 7, center=(1, 2, 3, 4), fmt={4: CNT, 5: MONEY, 6: MONEY, 7: MONEY})
        dw.cell(i, 2).number_format = "dd-mm-yyyy"
    dl = FIRST + len(days) - 1; t = dl + 1
    dw.cell(t, 1, "Total"); dw.merge_cells(f"A{t}:C{t}")
    for col, L in ((4, "D"), (5, "E"), (6, "F"), (7, "G")):
        dw.cell(t, col, f"=SUM({L}{FIRST}:{L}{dl})")
    style_row(dw, t, 0, 7, center=(1, 4), fmt={4: CNT, 5: MONEY, 6: MONEY, 7: MONEY}, total=True)
    dw.freeze_panes = f"A{FIRST}"; dw.print_title_rows = "6:6"; dw.page_setup.orientation = "portrait"

    # ---- Month-wise ----
    mw = wb.create_sheet("Month-wise", 1)
    header(mw, "MONTH-WISE LR REPORT", 6, (6, 16, 10, 17, 17, 17))
    head_row(mw, ["SN", "Month", "No. of LR", "Total (Rs)", "Received (Rs)", "Balance (Rs)"])
    months = _months(d_from, d_to)
    for n, m1 in enumerate(months):
        i = FIRST + n
        nxt = dt.date(m1.year + (m1.month == 12), m1.month % 12 + 1, 1)
        lo, hi = max(m1, d_from), min(nxt - dt.timedelta(days=1), d_to)
        mw.cell(i, 1, n + 1); mw.cell(i, 2, m1.strftime("%B %Y"))
        cond = f'{RNG("B")},">="&DATE({lo.year},{lo.month},{lo.day}),{RNG("B")},"<="&DATE({hi.year},{hi.month},{hi.day})'
        mw.cell(i, 3, f"=COUNTIFS({cond})")
        mw.cell(i, 4, f"=SUMIFS({RNG('K')},{cond})")
        mw.cell(i, 5, f"=SUMIFS({RNG('L')},{cond})")
        mw.cell(i, 6, f"=D{i}-E{i}")
        style_row(mw, i, n, 6, center=(1, 2, 3), fmt={3: CNT, 4: MONEY, 5: MONEY, 6: MONEY})
    ml = FIRST + len(months) - 1; t = ml + 1
    mw.cell(t, 1, "Total"); mw.merge_cells(f"A{t}:B{t}")
    for col, L in ((3, "C"), (4, "D"), (5, "E"), (6, "F")):
        mw.cell(t, col, f"=SUM({L}{FIRST}:{L}{ml})")
    style_row(mw, t, 0, 6, center=(1, 3), fmt={3: CNT, 4: MONEY, 5: MONEY, 6: MONEY}, total=True)
    mw.freeze_panes = f"A{FIRST}"; mw.page_setup.orientation = "portrait"
    wb.active = 0
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def reports_page():
    import pandas as pd
    st.subheader("📊 LR Reports")
    today = dt.date.today()
    fy0 = today.year if today.month >= 4 else today.year - 1
    mode = st.radio("Kis samay ki report?", ["Is mahina", "Mahina chunein", "Financial year", "Apni dates"], horizontal=True, key="rp_mode")
    if mode == "Is mahina":
        d_from, d_to = today.replace(day=1), today
    elif mode == "Mahina chunein":
        opts = []
        y, m = today.year, today.month
        for _ in range(24):
            opts.append(dt.date(y, m, 1)); m -= 1
            if m == 0:
                y, m = y - 1, 12
        m1 = st.selectbox("Mahina", opts, format_func=lambda x: x.strftime("%B %Y"), key="rp_month")
        nxt = dt.date(m1.year + (m1.month == 12), m1.month % 12 + 1, 1)
        d_from, d_to = m1, min(nxt - dt.timedelta(days=1), today) if m1 <= today else nxt - dt.timedelta(days=1)
    elif mode == "Financial year":
        fy = st.selectbox("Financial year", [fy0 - k for k in range(5)], format_func=lambda y: f"{y}-{str(y + 1)[2:]} (Apr {y} - Mar {y + 1})", key="rp_fy")
        d_from, d_to = dt.date(fy, 4, 1), min(dt.date(fy + 1, 3, 31), today)
    else:
        c1, c2 = st.columns(2)
        d_from = c1.date_input("Kab se", value=today.replace(day=1), format="DD-MM-YYYY", key="rp_from")
        d_to = c2.date_input("Kab tak", value=today, format="DD-MM-YYYY", key="rp_to")
        if d_to < d_from:
            st.error("'Kab tak' ki date 'Kab se' ke baad honi chahiye."); return
    try:
        rows = report_data(d_from, d_to)
    except Exception as e:
        st.error(f"LR nahi mil paye: {e}"); return
    fr = sum(lr_total(r) for r in rows); adv = sum(lr_received(r) for r in rows)
    st.caption(f"{d_from.strftime('%d-%m-%Y')} se {d_to.strftime('%d-%m-%Y')}")
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Kul LR", len(rows)); k2.metric("Total", f"₹ {inr(fr)}"); k3.metric("Received", f"₹ {inr(adv)}"); k4.metric("Balance", f"₹ {inr(fr - adv)}")
    if not rows:
        st.info("Is samay mein koi LR nahi bani.")
    if rows and cur_scope() is None and len(branches()) > 1:
        st.markdown("**🏢 Branch-wise**")
        st.dataframe(pd.DataFrame([{"Branch": v["name"], "No. of LR": len(x), "Total": inr(sum(map(lr_total, x))), "Received": inr(sum(map(lr_received, x))), "Balance": inr(sum(map(lr_balance, x)))}
                                   for k, v in branches().items() for x in [[r for r in rows if branch_of(r) == k]]]), hide_index=True, use_container_width=True)
    t1, t2, t3 = st.tabs(["📅 Day-wise", "🗓️ Month-wise", "📄 LR list"])
    with t1:
        by = {}
        for r in rows:
            g = by.setdefault(_lr_date(r), [0, 0.0, 0.0]); g[0] += 1; g[1] += lr_total(r); g[2] += lr_received(r)
        st.dataframe(pd.DataFrame([{"Date": dd.strftime("%d-%m-%Y"), "Day": dd.strftime("%A"), "No. of LR": v[0],
                                    "Total": inr(v[1]), "Received": inr(v[2]), "Balance": inr(v[1] - v[2])}
                                   for dd, v in sorted(by.items())]), hide_index=True, use_container_width=True)
        st.caption("Screen par sirf LR wale din. Excel mein poore samay ka har din aata hai.")
    with t2:
        bm = {}
        for r in rows:
            k = _lr_date(r).replace(day=1); g = bm.setdefault(k, [0, 0.0, 0.0]); g[0] += 1; g[1] += lr_total(r); g[2] += lr_received(r)
        st.dataframe(pd.DataFrame([{"Month": k.strftime("%B %Y"), "No. of LR": v[0], "Total": inr(v[1]), "Received": inr(v[2]),
                                    "Balance": inr(v[1] - v[2])} for k, v in sorted(bm.items())]), hide_index=True, use_container_width=True)
    with t3:
        pick_table(pd.DataFrame([{"Date": _lr_date(r).strftime("%d-%m-%Y"), "RGP No": r["lr_no"], "Sender": r.get("consignor", ""),
                                    "Receiver": r.get("consignee", ""), "From": r.get("frm", ""), "To": r.get("to", ""),
                                    "Truck": r.get("truck", ""), "Total": inr(lr_total(r))} for r in rows]), [A_lr(r) for r in rows], "tb3")
        st.caption(CLICK)
    st.download_button("📥 Excel Report download karein (Day-wise + Month-wise + LR Details)", report_xlsx(rows, d_from, d_to),
                       file_name=f"LR_Report_{d_from.strftime('%d-%m-%Y')}_to_{d_to.strftime('%d-%m-%Y')}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary", use_container_width=True)
    rk_lr_pdf(rows, d_from, d_to)

# ---------- Login: User ID + password ----------
import secrets as _secrets

def _pw_hash(pw, salt=None):
    salt = salt or _secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 200_000).hex()
    return f"{salt}${h}"

def _pw_ok(pw, stored):
    try:
        salt, h = stored.split("$", 1)
        return hmac.compare_digest(_pw_hash(pw, salt).split("$", 1)[1], h)
    except Exception:
        return False

def pw_get():
    """Saved password ka hash ('' = abhi password nahi bana). Online ho to Supabase, warna lr.db."""
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + f"/rest/v1/{TABLE}?select=data&lr_no=eq.{PW_ROW}", headers=sb[1], timeout=20)
        _chk(r)
        rows = r.json()
        return rows[0]["data"] if rows else ""
    with db() as c:
        r = c.execute("select v from settings where k='APP_PASSWORD_HASH'").fetchone()
    return r[0] if r and r[0] else ""

def _login_header(name, emoji="🚚", logo_file="logo.png"):
    """Login page par beech mein company ka logo aur naam (logo na ho to purana title)."""
    import base64, html as _h
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), logo_file)
    if os.path.exists(p):
        try:
            b64 = base64.b64encode(open(p, "rb").read()).decode()
            st.markdown(
                f'<div style="text-align:center;margin:6px 0 2px"><img src="data:image/png;base64,{b64}" '
                f'style="max-height:140px;max-width:85%;object-fit:contain"></div>'
                f'<h2 style="text-align:center;margin:4px 0 10px">{_h.escape(str(name))}</h2>', unsafe_allow_html=True)
            return
        except Exception:
            pass
    st.title(f"{emoji} {name}")


def _uid(x):
    return re.sub(r"[^a-z0-9._-]", "", str(x or "").strip().lower())

@st.cache_resource
def _login_fails():
    return {}

def login_try(uid, pw):
    """(user id, '') ya ('', galti). 5 baar galat ho to 1 minute ruko."""
    import time
    uid = _uid(uid); F = _login_fails(); n, till = F.get(uid, (0, 0))
    if time.time() < till:
        return "", "Bahut baar galat password dala gaya. 1 minute baad koshish karein."
    _kv_soft.clear()
    u = users_get().get(uid)
    master = str(S.get("MASTER_PASSWORD", "")).strip()
    if u and u.get("on", True) and pw and (_pw_ok(pw, u.get("pw") or "") or (u.get("admin") and master and hmac.compare_digest(pw.encode(), master.encode()))):
        F.pop(uid, None)
        return uid, ""
    if len(F) > 500:
        F.clear()
    F[uid] = (0, time.time() + 60) if n + 1 >= 5 else (n + 1, 0)
    return "", "User ID ya password galat hai, ya ye ID band hai."

def _signed_in(uid):
    ss = st.session_state
    for k in list(ss.keys()):      # pichhle user ka form / list is user ko na dikhe
        del ss[k]
    ss["auth"], ss["uid"], ss["pw_mark"] = True, uid, str(users_get()[uid].get("pw"))[-12:]

def logout():
    for k in list(st.session_state.keys()):
        del st.session_state[k]

def login_gate():
    ss = st.session_state
    try:
        users = users_get()
    except Exception as e:
        st.error(f"Login check nahi ho paya: {e}")
        st.stop()
    if ss.get("auth"):
        u = users.get(ss.get("uid"))
        if u and u.get("on", True) and str(u.get("pw"))[-12:] == ss.get("pw_mark"):
            return
        logout()                  # ID band / hatai gayi, ya password badal gaya
    _login_header(cfg("COMPANY_NAME"), "🚚")
    if not users:
        st.subheader("🔐 Admin banayein")
        st.caption("Pehli baar: Admin ka User ID aur password rakhein. Baaki users aur branches Admin baad mein andar se banayega.")
        with st.form("pw_new"):
            uid = st.text_input("Admin User ID", value="admin")
            p1 = st.text_input("Naya password", type="password")
            p2 = st.text_input("Password dobara", type="password")
            if st.form_submit_button("✅ Admin banayein", type="primary", use_container_width=True):
                if len(_uid(uid)) < 3:
                    st.error("User ID kam se kam 3 akshar ka rakhein (a-z, 0-9).")
                elif len(p1) < 4:
                    st.error("Password kam se kam 4 akshar ka rakhein.")
                elif p1 != p2:
                    st.error("Dono password ek jaise nahi hain.")
                else:
                    try:
                        users_put({_uid(uid): {"name": "Admin", "branch": HO, "admin": True, "on": True, "pw": _pw_hash(p1)}})
                    except Exception as e:
                        st.error(f"Save nahi hua: {e}")
                    else:
                        _signed_in(_uid(uid)); st.rerun()
    else:
        st.subheader("🔐 Login")
        if any(u.get("old") for u in users.values()):
            st.info("Ab login User ID se hota hai. Admin ka User ID: admin, password: wahi purana.")
        with st.form("pw_login"):
            uid = st.text_input("User ID")
            p = st.text_input("Password", type="password")
            if st.form_submit_button("🔓 Login", type="primary", use_container_width=True):
                ok, err = login_try(uid, p)
                if ok:
                    _signed_in(ok); st.rerun()
                else:
                    st.error(err)
    st.stop()

def password_page():
    ss = st.session_state
    st.subheader("Apna password badlein")
    with st.form("pw_change", clear_on_submit=True):
        old = st.text_input("Purana password", type="password")
        n1 = st.text_input("Naya password", type="password")
        n2 = st.text_input("Naya password dobara", type="password")
        if st.form_submit_button("💾 Password badlein", type="primary", use_container_width=True):
            try:
                _kv_soft.clear(); us = users_get(); me = us[ss["uid"]]
                master = str(S.get("MASTER_PASSWORD", "")).strip()
                if not (_pw_ok(old, me.get("pw") or "") or (me.get("admin") and master and hmac.compare_digest(old.encode(), master.encode()))):
                    st.error("Purana password galat hai.")
                elif len(n1) < 4:
                    st.error("Naya password kam se kam 4 akshar ka rakhein.")
                elif n1 != n2:
                    st.error("Naye dono password ek jaise nahi hain.")
                else:
                    me["pw"] = _pw_hash(n1); users_put(us); ss["pw_mark"] = me["pw"][-12:]
                    st.success("Password badal gaya. Agli baar naya password daalein.")
            except Exception as e:
                st.error(f"Password nahi badla: {e}")
    st.caption("Admin password bhool jaaye to Secrets mein MASTER_PASSWORD = \"koi password\" daalkar Admin ID ke saath usse khol sakta hai." if is_admin()
               else "Password bhool jaayein to Admin se naya password banwa lein.")
    st.divider()
    if st.button("🚪 Logout", use_container_width=True, key="lo2"):
        logout(); st.rerun()

def _us_load_cb():
    ss = st.session_state; k = ss.get("us_pick"); u = users_get().get(k) or {}
    ss["us_id"] = k if u else ""; ss["us_name"] = u.get("name", ""); ss["us_role"] = "Admin" if u.get("admin") else "User"
    ss["us_branch"] = u.get("branch") if u.get("branch") in branches() else HO
    ss["us_on"] = bool(u.get("on", True)); ss["us_pw"] = ""

def _us_save_cb():
    ss = st.session_state
    try:
        _kv_soft.clear(); us = users_get(); old = ss.get("us_pick"); new = old == "__new__"
        uid = _uid(ss.get("us_id")) if new else old
        pw = str(ss.get("us_pw") or ""); adm = ss.get("us_role") == "Admin"; on = bool(ss.get("us_on"))
        if len(uid) < 3:
            ss["usmsg"] = ("error", "User ID kam se kam 3 akshar ka rakhein (a-z, 0-9, bina space)."); return
        if new and uid in us:
            ss["usmsg"] = ("error", f"User ID '{uid}' pehle se hai. Doosra rakhein."); return
        if (new or pw) and len(pw) < 4:
            ss["usmsg"] = ("error", "Password kam se kam 4 akshar ka rakhein."); return
        if uid == ss.get("uid") and not (adm and on):
            ss["usmsg"] = ("error", "Apni khud ki Admin ID ko band ya User nahi bana sakte."); return
        rec = dict(us.get(uid) or {})
        rec.update(name=str(ss.get("us_name") or "").strip() or uid, admin=adm, branch=ss.get("us_branch") or HO, on=on)
        if pw:
            rec["pw"] = _pw_hash(pw)
        us[uid] = rec; users_put(us)
        if uid == ss.get("uid"):
            ss["pw_mark"] = rec["pw"][-12:]
        ss["usmsg"] = ("success", f"User '{uid}' save ho gaya ({'Admin - sab branch' if adm else branch_name(rec['branch'])}).")
        ss["us_pick"] = uid; _us_load_cb()
    except Exception as e:
        ss["usmsg"] = ("error", f"Save nahi hua: {e}")


def _br_load_cb():
    ss = st.session_state; b = branches().get(ss.get("br_pick")) or {}
    ss["br_name"], ss["br_lr"], ss["br_bill"] = b.get("name", ""), b.get("lr_prefix", ""), b.get("bill_prefix", "")

def _br_save_cb():
    ss = st.session_state
    try:
        _kv_soft.clear(); B = branches(); code = ss.get("br_pick")
        nm = re.sub(r"\s+", " ", str(ss.get("br_name") or "")).strip()
        lp, bp = str(ss.get("br_lr") or "").strip().upper(), str(ss.get("br_bill") or "").strip().upper()
        if not nm:
            ss["brmsg"] = ("error", "Branch ka naam zaroori hai."); return
        if code == "__new__":
            code = f"B{max([int(k[1:]) for k in B if re.fullmatch(r'B[0-9]+', k)] + [0]) + 1}"
        if any(k != code and v.get("name", "").lower() == nm.lower() for k, v in B.items()):
            ss["brmsg"] = ("error", f"Branch '{nm}' pehle se hai."); return
        for v, key, com, what in ((lp, "lr_prefix", "LR_PREFIX", "RGP"), (bp, "bill_prefix", "BILL_PREFIX", "Bill")):
            if v and v[-1].isdigit():
                ss["brmsg"] = ("error", f"{what} prefix ke aakhir mein number na rakhein (jaise RGPS, SRT-)."); return
            if v and (v == str(cfg(com)).strip().upper() or any(k != code and str(x.get(key, "")).upper() == v for k, x in B.items())):
                ss["brmsg"] = ("error", f"{what} prefix '{v}' pehle se kisi aur ka hai."); return
        B[code] = {"name": nm, "lr_prefix": lp, "bill_prefix": bp}
        kv_set(BRANCH_KEY, json.dumps(B, ensure_ascii=False)); _kv_soft.clear()
        ss["brmsg"] = ("success", f"Branch '{nm}' save ho gayi."); ss["br_pick"] = code; _br_load_cb()
    except Exception as e:
        ss["brmsg"] = ("error", f"Save nahi hui: {e}")


def _us_vis_cb(uid):
    """Toggle dabate hi save."""
    ss = st.session_state
    try:
        _kv_soft.clear(); us = users_get()
        if uid in us:
            us[uid]["all_lr"] = bool(ss.get("vis_" + uid)); users_put(us)
            ss["vismsg"] = ("success", f"{us[uid].get('name') or uid}: sabhi branch ki LR dekhna {'ON' if us[uid]['all_lr'] else 'OFF'} kar diya.")
    except Exception as e:
        ss["vismsg"] = ("error", f"Save nahi hua: {e}")

def users_page():
    ss = st.session_state
    st.subheader("👥 Users aur Branches")
    st.caption("Admin sab branch dekh aur badal sakta hai. User sirf apni branch ki LR, bill, party, payment aur report dekhta aur badalta hai.")
    B, us = branches(), users_get()
    st.markdown("#### 🏢 Branches")
    rows = lr_everyone()
    pick_table(pd.DataFrame([{"Branch": v["name"], "LR prefix": v.get("lr_prefix") or f"{cfg('LR_PREFIX')} (company)", "Bill prefix": v.get("bill_prefix") or f"{cfg('BILL_PREFIX')} (company)",
                                "Users": sum(1 for u in us.values() if not u.get("admin") and (u.get("branch") or HO) == k), "LR": sum(branch_of(r) == k for r in rows)} for k, v in B.items()]), [{"e": (_br_edit_cb, (k,)), "d": None if k == HO else ("branch", k)} for k in B], "br_tbl"); st.caption(CLICK)
    if ss.get("br_pick") not in ["__new__"] + list(B) or "br_name" not in ss:
        ss["br_pick"] = "__new__"; _br_load_cb()
    st.selectbox("Nayi branch jodein ya purani badlein", ["__new__"] + list(B), key="br_pick", on_change=_br_load_cb, format_func=lambda k: "➕ Nayi branch" if k == "__new__" else "✏️ " + B[k]["name"])
    with st.form("br_form"):
        st.text_input("Branch ka naam", key="br_name", placeholder="jaise Surat")
        a, b = st.columns(2)
        a.text_input("Is branch ka RGP prefix (zaroori nahi)", key="br_lr", placeholder="jaise RGPS")
        b.text_input("Is branch ka Bill prefix (zaroori nahi)", key="br_bill", placeholder="jaise RG/S/")
        st.caption("Prefix dene par us branch ke LR / bill ki apni alag ginti chalti hai. Khaali ho to sab branch ek hi ginti se number leti hain.")
        st.form_submit_button("💾 Branch save karein", type="primary", use_container_width=True, on_click=_br_save_cb)
    if ss["br_pick"] not in ("__new__", HO):
        delete_ui("branch", ss["br_pick"], "Ye branch")
    if "brmsg" in ss:
        kind, txt = ss.pop("brmsg"); getattr(st, kind)(txt)
    st.divider()
    st.markdown("#### 👁️ Sabhi branch ki LR dekhne ki chhoot")
    st.caption("ON: ye user 'Saved LR' page par sabhi branch ki booked LR dekh aur print kar sakta hai. Edit, delete, bill, payment aur report sirf apni branch ki rahegi. OFF: sirf apni branch ki LR.")
    if "vismsg" in ss:
        kind, txt = ss.pop("vismsg"); getattr(st, kind)(txt)
    vis = [k for k, u in us.items() if not u.get("admin")]
    if not vis:
        st.info("Pehle neeche se koi user banayein. Admin ko sab dikhta hi hai.")
    for k in vis:
        ss["vis_" + k] = bool(us[k].get("all_lr"))
        st.toggle(f"{us[k].get('name') or k}  ({k})  -  {branch_name(us[k].get('branch') or HO)}" + ("" if us[k].get("on", True) else "  -  ID band"), key="vis_" + k, on_change=_us_vis_cb, args=(k,))
    st.divider()
    st.markdown("#### 👤 Users")
    pick_table(pd.DataFrame([{"User ID": k, "Naam": u.get("name", ""), "Kaam": "Admin" if u.get("admin") else "User", "Branch": "Sab" if u.get("admin") else branch_name(u.get("branch") or HO),
                                "Sabhi LR dekhna": "Haan" if u.get("admin") or u.get("all_lr") else "Nahi", "Chalu": "Haan" if u.get("on", True) else "Band"} for k, u in us.items()]), [{"e": (_us_edit_cb, (k,)), "d": None if k == ss.get("uid") else ("user", k)} for k in us], "us_tbl"); st.caption(CLICK)
    if ss.get("us_pick") not in ["__new__"] + list(us) or "us_id" not in ss:
        ss["us_pick"] = "__new__"; _us_load_cb()
    st.selectbox("Naya user banayein ya purana badlein", ["__new__"] + list(us), key="us_pick", on_change=_us_load_cb, format_func=lambda k: "➕ Naya user" if k == "__new__" else f"✏️ {k} ({us[k].get('name', '')})")
    new = ss["us_pick"] == "__new__"
    with st.form("us_form"):
        a, b = st.columns(2)
        a.text_input("User ID (login ke liye)", key="us_id", disabled=not new, placeholder="jaise surat1")
        b.text_input("Naam", key="us_name")
        a.selectbox("Branch", list(B), key="us_branch", format_func=lambda k: B[k]["name"])
        b.radio("Kaam", ["User", "Admin"], key="us_role", horizontal=True, help="Admin ke liye branch ka farak nahi padta, wo sab dekhta hai.")
        st.text_input("Password" if new else "Naya password (khaali = wahi purana)", key="us_pw", type="password")
        st.checkbox("ID chalu hai (tick hata dein to login band)", key="us_on")
        st.form_submit_button("💾 User save karein", type="primary", use_container_width=True, on_click=_us_save_cb)
    if not new and ss["us_pick"] != ss.get("uid"):
        delete_ui("user", ss["us_pick"], f"User {ss['us_pick']}")
    if "usmsg" in ss:
        kind, txt = ss.pop("usmsg"); getattr(st, kind)(txt)

def _adm_branch_cb():
    """Admin ne upar branch badli: naye LR ka form bhi usi branch ka."""
    ss = st.session_state
    if not ss.get("edit_lr"):
        ss["f_branch"] = ss.get("adm_branch") or HO
        _form_branch_cb()

def _form_branch_cb():
    ss = st.session_state
    if not ss.get("edit_lr") and ss.get("f_lr_no") == ss.get("_auto_no"):
        ss["f_lr_no"] = ss["_auto_no"] = next_lr_no()

def user_bar():
    """Login kaun hai; admin ke liye branch ka chunav (saare page isi par chalte hain)."""
    ss = st.session_state; u = cur_user(); B = branches()
    if ss.pop("_adm_reset", False) or ss.get("adm_branch", "") not in [""] + list(B):
        ss["adm_branch"] = ""
    a, b = st.columns([4, 1])
    if u.get("admin"):
        a.selectbox("🏢 Kis branch ka data?", [""] + list(B), key="adm_branch", on_change=_adm_branch_cb, format_func=lambda k: B[k]["name"] if k else "Sabhi branch")
    else:
        a.markdown(f"🏢 Branch: **{branch_name(u.get('branch') or HO)}**")
    b.caption(f"👤 {u.get('name') or u['id']}")
    if b.button("🚪 Logout", key="lo1", use_container_width=True):
        logout(); st.rerun()

# ---------- TRUCK REPORT: truck number se - is truck mein kaun kaun si LR ka maal hai ----------
def load_day(r):
    """Truck mein maal chadhne ki date (na bhari ho to booking date)."""
    return str(r.get("load_date") or r.get("date") or "")

def units_txt(rows):
    t = sum(num(it.get("packages")) for r in rows for it in r["items"])
    return f"{t:g}"

def kg_txt(rows):
    ws = [w for w in (weight_kg(r) for r in rows) if w]
    return (inr(sum(ws))[:-3] if sum(ws) == int(sum(ws)) else inr(sum(ws))) + " KG" if ws else ""

def goods_txt(r):
    return "; ".join(" ".join(x for x in (it.get("packages"), it.get("packing"), it.get("descr")) if x) for it in r["items"])

def topay(r):
    return lr_balance(r) if r.get("ftype") == "To Pay" else 0.0

def by_dest(rows):
    out = {}
    for r in rows:
        k = str(r.get("to") or "-").strip().upper(); out.setdefault(k, []).append(r)
    return sorted(out.items())

def truck_head(rows, truck, day):
    drv = ", ".join(dict.fromkeys(x for x in (" ".join(y for y in (r.get("driver"), r.get("driver_mob")) if y) for r in rows) if x))
    return [("Truck No", truck), ("Loading Date", dmy(day) if day else "Sabhi dates"), ("Driver", drv or "-"), ("Total LR", str(len(rows)))]

def truck_pdf(rows, truck, day, amounts=True):
    """A4 landscape loading report - har LR ek line."""
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    GREEN, SOFT = colors.HexColor("#1B5E3A"), colors.HexColor("#EEF5F0")
    def P(s, sz=7.8, al=0, col=colors.black, bold=False):
        f = indic(s) or ("Ari-B" if bold else "Ari")
        return Paragraph(esc(s).replace("\n", "<br/>"), ParagraphStyle("p", fontName=f, fontSize=sz * (0.88 if indic(s) else 1), leading=sz * 1.22, alignment=al, textColor=col, shaping=1 if indic(s) else 0, splitLongWords=1))
    W = 806
    el = [P(cfg("COMPANY_NAME"), 17, 1, colors.HexColor("#8E3B2A"), True), Spacer(1, 6), P(cfg("COMPANY_ADDRESS"), 8, 1), P("Mob: " + cfg("MOBILES"), 8, 1), Spacer(1, 5)]
    h = truck_head(rows, truck, day)
    el.append(Table([[P("TRUCK LOADING REPORT", 11, 1, colors.white, True)]], colWidths=[W], style=[("BACKGROUND", (0, 0), (-1, -1), GREEN), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    el.append(Table([[P(f"{k}: {v}", 9.5, 0, bold=True) for k, v in h]], colWidths=[W * .22, W * .23, W * .40, W * .15], style=[("BOX", (0, 0), (-1, -1), .6, colors.grey), ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    el.append(Spacer(1, 5))
    heads = [("SN", 22, 1), ("RGP No", 50, 1), ("Booking\nDate", 56, 1), ("Sender", 110, 0), ("Receiver", 122, 0), ("From", 56, 0), ("To", 60, 0),
             ("Material", 126, 0), ("Units", 32, 1), ("Weight", 46, 1), ("E-way Bill", 66, 1)]
    if amounts:
        heads += [("Payment", 48, 1), ("Total Rs", 48, 2), ("To Pay Rs", 48, 2)]
    k_ = W / sum(x[1] for x in heads)
    body = [[P(a, 7.8, 1, colors.white, True) for a, _, _ in heads]]
    for i, r in enumerate(rows, 1):
        vals = [i, r["lr_no"], dmy(r["date"]), r["consignor"], "\n".join(x for x in (r["consignee"], r["consignee_mob"]) if x), r["frm"], r["to"],
                goods_txt(r), units_txt([r]) if any(it.get("packages") for it in r["items"]) else "", wtxt(r), r["eway"]]
        if amounts:
            vals += [r["ftype"], money(lr_total(r), "-"), money(topay(r), "-")]
        body.append([P(str(v), al=a) for v, (_, _, a) in zip(vals, heads)])
    tot = ["", "TOTAL", "", f"{len(rows)} LR", "", "", "", "", units_txt(rows), kg_txt(rows), ""]
    if amounts:
        tot += ["", money(sum(map(lr_total, rows)), "-"), money(sum(map(topay, rows)), "-")]
    body.append([P(str(v), al=a, bold=True) for v, (_, _, a) in zip(tot, heads)])
    el.append(Table(body, colWidths=[x[1] * k_ for x in heads], repeatRows=1, style=TableStyle([
        ("GRID", (0, 0), (-1, -1), .5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), GREEN), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, SOFT]), ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#F6E3DE")),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)])))
    dest = [[P(x, 8, 1, colors.white, True) for x in ("Destination", "LR", "Units", "Weight")]] + [[P(k, 8), P(str(len(v)), 8, 1), P(units_txt(v), 8, 1), P(kg_txt(v), 8, 1)] for k, v in by_dest(rows)]
    el += [Spacer(1, 8), Table(dest, colWidths=[170, 50, 60, 90], hAlign="LEFT", repeatRows=1, style=[("GRID", (0, 0), (-1, -1), .5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), GREEN), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]),
           KeepTogether([Spacer(1, 34), Table([[P("Loading Incharge", 9, 0, bold=True), P("Driver Signature", 9, 1, bold=True), P("For " + cfg("COMPANY_NAME"), 9, 2, bold=True)]], colWidths=[W / 3] * 3)])]
    buf = io.BytesIO()
    def foot(c, doc):
        c.setFont("Ari", 7.5); c.drawString(18, 12, f"{truck}  |  {h[1][1]}"); c.drawRightString(824, 12, f"Page {doc.page}")
    SimpleDocTemplate(buf, pagesize=(842, 595), leftMargin=12, rightMargin=12, topMargin=16, bottomMargin=24, title=f"Truck {truck}").build(el, onFirstPage=foot, onLaterPages=foot)
    return buf.getvalue()

def truck_xlsx(rows, truck, day, amounts=True):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as L
    thin = Side(style="thin", color="9E9E9E"); bx = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    heads = [("SN", 6), ("RGP No", 12), ("Booking Date", 13), ("Sender", 28), ("Receiver", 28), ("Receiver Mobile", 16), ("From", 15), ("To", 15),
             ("Material", 34), ("Units", 9), ("Weight (KG)", 13), ("Invoice No", 16), ("E-way Bill", 18)]
    if amounts:
        heads += [("Payment", 11), ("Total (Rs)", 13), ("To Pay (Rs)", 13)]
    n = len(heads); last = L(n); wb = Workbook(); ws = wb.active; ws.title = "Truck Report"
    def band(r, t, sz, col, fill=None, bold=True, h=18):
        ws.merge_cells(f"A{r}:{last}{r}"); x = ws.cell(r, 1, t); x.font = F(size=sz, bold=bold, color=col)
        x.alignment = Alignment(horizontal="center", vertical="center"); ws.row_dimensions[r].height = h
        if fill:
            x.fill = PatternFill("solid", fgColor=fill)
    band(1, cfg("COMPANY_NAME"), 16, "8E3B2A", h=26); band(2, cfg("COMPANY_ADDRESS"), 9.5, "333333", bold=False)
    band(3, "TRUCK LOADING REPORT", 12.5, "FFFFFF", "1B5E3A", h=22)
    band(4, "     |     ".join(f"{k}: {v}" for k, v in truck_head(rows, truck, day)), 10.5, "000000", "EEF5F0", h=22)
    for i, (t, w) in enumerate(heads, 1):
        x = ws.cell(6, i, t); x.font = F(size=10, bold=True, color="FFFFFF"); x.fill = PatternFill("solid", fgColor="8E3B2A"); x.border = bx
        x.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); ws.column_dimensions[L(i)].width = w
    ws.row_dimensions[6].height = 24
    for k, r in enumerate(rows):
        try:
            bd = dt.date.fromisoformat(r["date"])
        except ValueError:
            bd = r["date"]
        vals = [k + 1, r["lr_no"], bd, r["consignor"], r["consignee"], r["consignee_mob"], r["frm"], r["to"], goods_txt(r), num(units_txt([r])), weight_kg(r), r["invoice"], r["eway"]]
        if amounts:
            vals += [r["ftype"], lr_total(r), topay(r)]
        for i, v in enumerate(vals, 1):
            x = ws.cell(7 + k, i, v); x.font = F(size=10); x.border = bx
            if isinstance(v, str):
                x.data_type = "s"
            x.alignment = Alignment(vertical="center", wrap_text=True, horizontal="center" if i in (1, 2, 3, 10, 14) else None)
        ws.cell(7 + k, 3).number_format = "dd-mm-yyyy"
        _xl_wrap_row(ws, 7 + k, [(4, 28), (5, 28), (9, 34)])
    e = 6 + len(rows); t = e + 1
    ws.cell(t, 1, "Total")
    for i in [10, 11] + ([15, 16] if amounts else []):
        ws.cell(t, i, f"=SUM({L(i)}7:{L(i)}{e})")
    for i in range(1, n + 1):
        x = ws.cell(t, i); x.font = F(size=10, bold=True); x.border = bx; x.fill = PatternFill("solid", fgColor="F6E3DE")
        if i >= 15:
            for rr in range(7, t + 1):
                ws.cell(rr, i).number_format = "#,##0.00"
    ws.freeze_panes = "A7"; ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape"; ws.page_setup.paperSize = ws.PAPERSIZE_A4; ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.print_title_rows = "6:6"
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def _truck_load_cb():
    """Chuni hui LR ek saath truck mein chadhao."""
    ss = st.session_state
    trk, nos = tnorm(ss.get("tl_truck")), ss.get("tl_nos") or []
    if not trk or not nos:
        ss["tmsg"] = ("error", "Truck number aur kam se kam ek LR chunein."); return
    try:
        for no in nos:
            d = lr_get(no)
            if d:
                d.update(truck=trk, load_date=str(ss["tl_date"]), driver=str(ss.get("tl_driver", "")).strip(), driver_mob=str(ss.get("tl_mob", "")).strip())
                d.setdefault("bill", None); d.setdefault("billed_in", None)
                lr_save(d, remember=False)
        ss["tmsg"] = ("success", f"{len(nos)} LR truck {trk} mein chadh gayi.")
        ss["tl_nos"] = []; ss["tr_pick"] = ss["tr_for"] = trk; ss["tr_day"] = str(ss["tl_date"])
        if ss.get("edit_lr") in nos:
            ss["f_truck"] = trk; ss["f_load_date"] = ss["tl_date"]
    except Exception as e:
        ss["tmsg"] = ("error", f"Truck mein nahi chadhi: {e}")

def _truck_unload_cb():
    ss = st.session_state; nos = ss.get("tu_nos") or []
    try:
        for no in nos:
            d = lr_get(no)
            if d:
                d.update(truck="", load_date="", driver="", driver_mob=""); d.setdefault("bill", None); d.setdefault("billed_in", None)
                lr_save(d, remember=False)
        ss["tmsg"] = ("success", f"{len(nos)} LR truck se utaar di."); ss["tu_nos"] = []
        if ss.get("edit_lr") in nos:
            ss["f_truck"] = ""; ss["f_load_date"] = None
    except Exception as e:
        ss["tmsg"] = ("error", f"Nahi utri: {e}")

def truck_page():
    ss = st.session_state
    st.subheader("🚛 Truck Report")
    st.caption("Truck number chunein - us truck mein jitni bhi LR ka maal loaded hai, sab yahan dikhega.")
    try:
        rows = lr_all()
    except Exception as e:
        st.error(f"LR nahi mil paye: {e}"); return
    line = lambda r: f"{r['lr_no']} | {dmy(r['date'])} | {r['consignor']} → {r['consignee']} | {r['to']} | {goods_txt(r)[:40]}"
    byno = {r["lr_no"]: r for r in rows}
    if "tmsg" in ss:
        kind, txt = ss.pop("tmsg"); getattr(st, kind)(txt)
    free = [r["lr_no"] for r in rows if not tnorm(r["truck"])]
    with st.expander(f"➕ LR ko truck mein chadhayein ({len(free)} LR bina truck ke)"):
        ss.setdefault("tl_date", dt.date.today()); ss.setdefault("tl_nos", [])
        ss["tl_nos"] = [x for x in ss["tl_nos"] if x in free]
        a, b = st.columns(2)
        a.text_input("Truck number", key="tl_truck", placeholder="GJ06AB1234", on_change=_truck_cb, args=("tl_truck",))
        b.date_input("Loading date", key="tl_date", format="DD-MM-YYYY")
        a.text_input("Driver ka naam", key="tl_driver"); b.text_input("Driver mobile", key="tl_mob")
        st.multiselect("Kaun kaun si LR?", free, key="tl_nos", format_func=lambda n: line(byno[n]))
        st.button("🚛 Truck mein chadhayein", type="primary", use_container_width=True, on_click=_truck_load_cb)
    trucks = {}
    for r in rows:
        if tnorm(r["truck"]):
            trucks.setdefault(tnorm(r["truck"]), []).append(r)
    if not trucks:
        st.info("Abhi kisi LR mein truck number nahi hai. LR form mein Truck No. bharein, ya upar se LR ko truck mein chadhayein."); return
    opts = sorted(trucks, key=lambda t: max(load_day(r) for r in trucks[t]), reverse=True)
    if ss.get("tr_pick") not in opts:
        ss["tr_pick"] = opts[0]
    a, b = st.columns(2)
    trk = a.selectbox("Truck number", opts, key="tr_pick", format_func=lambda t: f"{t}  ({len(trucks[t])} LR)")
    mine = trucks[trk]
    days = sorted({load_day(r) for r in mine}, reverse=True)
    if ss.get("tr_for") != trk or ss.get("tr_day") not in days + [""]:   # truck badla: uska sabse naya trip
        ss["tr_day"], ss["tr_for"] = days[0], trk
    day = b.selectbox("Loading date (trip)", days + [""], key="tr_day",
                      format_func=lambda x: f"{dmy(x)}  ({sum(load_day(r) == x for r in mine)} LR)" if x else f"Sabhi dates ({len(mine)} LR)")
    sel = sorted([r for r in mine if not day or load_day(r) == day], key=lambda r: (str(r["to"]).upper(), r["date"], r["lr_no"]))
    amt = st.checkbox("Report mein bhada / amount dikhayein", value=True, key="tr_amt")
    k = st.columns(4)
    k[0].metric("LR", len(sel)); k[1].metric("Units", units_txt(sel)); k[2].metric("Weight", kg_txt(sel) or "-")
    k[3].metric("To Pay", "₹ " + money(sum(map(topay, sel)), "0") if amt else "-")
    drv = truck_head(sel, trk, day)[2][1]
    if drv != "-":
        st.caption("Driver: " + drv)
    tab = []
    for i, r in enumerate(sel, 1):
        x = {"SN": i, "RGP No": r["lr_no"], "Booking": dmy(r["date"]), "Sender": r["consignor"], "Receiver": r["consignee"], "Mobile": r["consignee_mob"],
             "From": r["frm"], "To": r["to"], "Material": goods_txt(r), "Units": units_txt([r]), "Weight": wtxt(r), "E-way Bill": r["eway"]}
        if amt:
            x.update({"Payment": r["ftype"], "Total": money(lr_total(r)), "To Pay": money(topay(r))})
        tab.append(x)
    pick_table(pd.DataFrame(tab), [A_lr(r) for r in sel], "tb4")
    st.caption(CLICK)
    st.markdown("**Kis sheher ka kitna maal**")
    st.dataframe(pd.DataFrame([{"Destination": n, "LR": len(v), "Units": units_txt(v), "Weight": kg_txt(v)} for n, v in by_dest(sel)]), hide_index=True, use_container_width=True)
    name = f"Truck_{trk}_{dmy(day) if day else 'Sabhi'}"
    pdf = truck_pdf(sel, trk, day, amt)
    c1, c2, c3 = st.columns(3)
    c1.download_button("📄 PDF", pdf, file_name=name + ".pdf", mime="application/pdf", type="primary", use_container_width=True)
    c2.download_button("📥 Excel", truck_xlsx(sel, trk, day, amt), file_name=name + ".xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
    with c3:
        print_button(pdf, "🖨️ Print", "ptruck")
    with st.expander("⬇️ Galti se chadhi LR ko truck se utaarein"):
        nos = [r["lr_no"] for r in sel]
        ss["tu_nos"] = [x for x in ss.get("tu_nos", []) if x in nos]
        st.multiselect("LR chunein", nos, key="tu_nos", format_func=lambda n: line(byno[n]))
        st.button("Truck se utaarein", on_click=_truck_unload_cb, disabled=not ss["tu_nos"])


# ---------- 📗 PARTY LEDGER: Sender / Receiver ka khaata - daily, weekly, monthly; PDF, Excel, WhatsApp Web ----------
LIVE_URL = "https://rapid-group.streamlit.app"   # Company Details mein app ka link na ho to online ledger link ke liye
PAY_PRE = "__PAY__"                              # har entry ki apni row, taaki do log ek saath likhein to koi entry na mite
LINK_DAYS = 90

def ist_today():
    """India ki aaj ki date (online server ki ghadi UTC mein hoti hai)."""
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5, minutes=30)).date()

def pay_everyone():
    """Party se mile payment aur purana bakaya ki entries."""
    sb = _sb(); vals = []
    if sb:
        import requests
        while True:
            r = requests.get(sb[0] + f"/rest/v1/{TABLE}?select=lr_no,data&lr_no=like.{PAY_PRE}*&order=lr_no.asc&limit=1000&offset={len(vals)}", headers=sb[1], timeout=20)
            _chk(r)
            part = r.json(); vals += [(x["lr_no"], x["data"]) for x in part]
            if len(part) < 1000:
                break
    else:
        with db() as c:
            vals = list(c.execute("select k, v from settings where substr(k, 1, ?) = ?", (len(PAY_PRE), PAY_PRE)))
    return [dict(json.loads(v), id=k) for k, v in vals if str(k).startswith(PAY_PRE) and v]

def pay_all():
    sc = cur_scope()
    return [p for p in pay_everyone() if sc is None or branch_of(p) == sc]

def pay_delete(key):
    if not str(key).startswith(PAY_PRE):
        return
    if key not in [p["id"] for p in pay_all()]:
        raise PermissionError("Ye entry aapki branch ki nahi hai.")
    sb = _sb()
    if sb:
        import requests
        _chk(requests.delete(sb[0] + f"/rest/v1/{TABLE}?lr_no=eq.{quote(key)}", headers=sb[1], timeout=20))
        return
    with db() as c:
        c.execute("delete from settings where k=?", (key,))

def lr_account(r, byno):
    """LR ka bhada kis party ke khaate mein: (party, rakam, bill no). Bill bana ho to bill wali party aur bill ki rakam;
    warna To Pay = Receiver, Paid = Sender, TBB = Bill To ('Doosri party' chuni ho to hamesha wahi)."""
    lead = r if r.get("bill") else byno.get(_norm_no((r.get("billed_in") or {}).get("lr"))) or {}
    b = lead.get("bill") or {}
    if b.get("buyer"):
        ln = next((x for x in bill_lines(lead, b) if _norm_no(x.get("lr_no")) == _norm_no(r["lr_no"])), None)
        return b["buyer"], round(num((ln or {}).get("amount")), 2) or lr_total(r), str(b.get("inv_no") or "")
    if r.get("bill_kind") == "Other" and r.get("billto"):
        who = r["billto"]
    elif r.get("ftype") == "To Pay":
        who = r.get("consignee")
    elif r.get("ftype") == "Paid":
        who = r.get("consignor")
    else:
        who = r.get("billto") or r.get("consignor")
    return who or r.get("consignor") or "", lr_total(r), ""

def ledger_make(party, d1, d2, every=False, rows=None, pays=None):
    """Party ka khaata. every=True: jin LR ka bhada doosri party degi wo bhi isi khaate mein."""
    rows = lr_all() if rows is None else rows
    pays = pay_all() if pays is None else pays
    me = _pkey(party); byno = {_norm_no(r["lr_no"]): r for r in rows}
    ent, other = [], 0
    for r in rows:
        day = _lr_date(r)
        if not day:
            continue
        who, amt, inv = lr_account(r, byno)
        roles = [t for t, k in (("Sender", "consignor"), ("Receiver", "consignee")) if _pkey(r.get(k)) == me]
        mine = _pkey(who) == me
        if not mine and not roles:
            continue
        opp = r["consignee"] if "Sender" in roles else r["consignor"] if "Receiver" in roles else f"{r['consignor']} / {r['consignee']}"
        txt = " | ".join(x for x in (f"{r['frm']} - {r['to']}".strip(" -"), goods_txt(r), ("To: " if "Sender" in roles else "From: " if roles else "") + opp if opp.strip(" /") else "",
                                     f"Bill {inv}" if inv else "") if x)
        e = {"date": day, "o": 0, "no": r["lr_no"], "txt": txt, "type": r["ftype"], "dr": 0.0, "cr": 0.0}
        if mine or every:
            got = num(r.get("advance")) or (amt if r.get("ftype") == "Paid" else 0.0)
            ent.append(dict(e, dr=amt))
            if got:
                ent.append(dict(e, o=1, txt="Bhada mila (Paid)" if not num(r.get("advance")) else "Advance mila", type="", cr=got))
        else:
            if d1 <= day <= d2:
                other += 1
            ent.append(dict(e, txt=txt + f" | Bhada {who} dega"))
    for p in pays:
        if _pkey(p.get("party")) != me:
            continue
        try:
            day = dt.date.fromisoformat(str(p.get("date")))
        except ValueError:
            continue
        due = p.get("kind") == "due"
        txt = " | ".join(x for x in ("Purana bakaya" if due else "Payment mila", "" if due else p.get("mode"), p.get("note")) if x)
        ent.append({"date": day, "o": -1 if due else 2, "no": "", "txt": txt, "type": "", "dr": num(p["amount"]) if due else 0.0, "cr": 0.0 if due else num(p["amount"])})
    ent.sort(key=lambda e: (e["date"], e["o"] if e["o"] in (-1, 2) else 0, e["no"], e["o"]))
    opening = round(sum(e["dr"] - e["cr"] for e in ent if e["date"] < d1), 2)
    cur = [e for e in ent if d1 <= e["date"] <= d2]; bal = opening
    for e in cur:
        bal = round(bal + e["dr"] - e["cr"], 2); e["bal"] = bal
    return {"party": party, "from": d1, "to": d2, "rows": cur, "opening": opening, "closing": bal, "other": other,
            "dr": round(sum(e["dr"] for e in cur), 2), "cr": round(sum(e["cr"] for e in cur), 2)}

def drcr(x):
    """+ = party se lena (Dr), - = party ka jama (Cr)."""
    return f"{inr(abs(x))} {'Dr' if x > 0 else 'Cr'}" if round(x, 2) else "0.00"

def led_period(L):
    if L.get("period"):
        return L["period"]
    a, b = L["from"].strftime("%d-%m-%Y"), L["to"].strftime("%d-%m-%Y")
    return a if a == b else f"{a} se {b}"

def led_name(L):
    who = re.sub(r"[^\w\- ]", "", L["party"]).strip() or "Party"
    return f"Ledger_{who}_{led_period(L).replace(' ', '_')}".replace(" ", "_")

def led_who(L):
    r = party_rec(L["party"])
    return " | ".join(x for x in (full_addr(r.get("addr"), r.get("city")).replace("\n", ", "), f"Mob: {r['mob']}" if r.get("mob") else "", f"GSTIN: {r['gstin']}" if r.get("gstin") else "") if x)

def ledger_pdf(L):
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    GREEN, SOFT, TOT = colors.HexColor("#1B5E3A"), colors.HexColor("#EEF5F0"), colors.HexColor("#F6E3DE")
    def P(s, sz=8, al=0, col=colors.black, bold=False):
        f = indic(s) or ("Ari-B" if bold else "Ari")
        return Paragraph(esc(s), ParagraphStyle("p", fontName=f, fontSize=sz * (0.88 if indic(s) else 1), leading=sz * 1.25, alignment=al, textColor=col, shaping=1 if indic(s) else 0, splitLongWords=1))
    W = 555
    el = [P(cfg("COMPANY_NAME"), 17, 1, colors.HexColor("#8E3B2A"), True), Spacer(1, 6), P(cfg("COMPANY_ADDRESS"), 8, 1),
          P(f"Mob: {cfg('MOBILES')}  |  GSTIN: {cfg('GSTIN')}", 8, 1), Spacer(1, 5),
          Table([[P("PARTY LEDGER", 11, 1, colors.white, True)]], colWidths=[W], style=[("BACKGROUND", (0, 0), (-1, -1), GREEN), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)])]
    who = led_who(L)
    el.append(Table([[[P(L["party"], 10.5, 0, bold=True)] + ([P(who, 8)] if who else []), P("Period: " + led_period(L), 9, 2, bold=True)]], colWidths=[W * .62, W * .38],
                    style=[("BOX", (0, 0), (-1, -1), .6, colors.grey), ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    el.append(Spacer(1, 5))
    body = [[P(x, 8, 1, colors.white, True) for x in ("Date", "RGP No", "Particulars", "Type", "Debit (Rs)", "Credit (Rs)", "Balance (Rs)")]]
    body.append([P("")] * 2 + [P("Opening Balance", bold=True)] + [P("")] * 3 + [P(drcr(L["opening"]), al=2, bold=True)])
    for e in L["rows"]:
        body.append([P(e["date"].strftime("%d-%m-%Y"), al=1), P(e["no"], al=1), P(e["txt"]), P(e["type"], al=1),
                     P(inr(e["dr"]) if e["dr"] else "", al=2), P(inr(e["cr"]) if e["cr"] else "", al=2), P(drcr(e["bal"]), al=2)])
    body.append([P("")] * 2 + [P("Total", bold=True), P(""), P(inr(L["dr"]), al=2, bold=True), P(inr(L["cr"]), al=2, bold=True), P("")])
    body.append([P("")] * 2 + [P("Closing Balance", 9, bold=True)] + [P("")] * 3 + [P(drcr(L["closing"]), 9, 2, bold=True)])
    el.append(Table(body, colWidths=[56, 52, 191, 38, 68, 68, 82], repeatRows=1, style=TableStyle([
        ("GRID", (0, 0), (-1, -1), .5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), GREEN), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BACKGROUND", (0, 1), (-1, 1), SOFT), ("BACKGROUND", (0, -2), (-1, -1), TOT),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)])))
    el += [Spacer(1, 6), P("Dr = party se lena hai, Cr = party ka jama hai.", 7.5)]
    bank = [f"{k}: {v}" for k, v in (("Bank", cfg("BANK_NAME")), ("A/c", cfg("BANK_AC")), ("IFSC", cfg("BANK_IFSC"))) if v]
    if bank and L["closing"] > 0:
        el += [Spacer(1, 4), P("Payment ke liye - " + ", ".join(bank), 9, bold=True)]
    el += [Spacer(1, 30), P("For " + cfg("COMPANY_NAME"), 9, 2, bold=True)]
    buf = io.BytesIO()
    def foot(c, doc):
        c.setFont("Ari", 7.5); c.drawRightString(575, 14, f"Page {doc.page}")
    SimpleDocTemplate(buf, pagesize=(595, 842), leftMargin=14, rightMargin=14, topMargin=20, bottomMargin=28, title="Party Ledger").build(el, onFirstPage=foot, onLaterPages=foot)
    return buf.getvalue()

def ledger_xlsx(L):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    thin = Side(style="thin", color="9E9E9E"); bx = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    fill = lambda c: PatternFill("solid", fgColor=c)
    wb = Workbook(); ws = wb.active; ws.title = "Party Ledger"
    for r, (t, sz, col, bg, h) in enumerate(((cfg("COMPANY_NAME"), 16, "8E3B2A", None, 26), (cfg("COMPANY_ADDRESS"), 9.5, "333333", None, 18), ("PARTY LEDGER", 12.5, "FFFFFF", "1B5E3A", 22),
                                             (f"{L['party']}     |     Period: {led_period(L)}", 11, "000000", "EEF5F0", 22), (led_who(L), 9.5, "333333", None, 18)), 1):
        ws.merge_cells(f"A{r}:G{r}"); x = ws.cell(r, 1, t); x.data_type = "s"; x.font = F(size=sz, bold=r not in (2, 5), color=col)
        x.alignment = Alignment(horizontal="center", vertical="center"); ws.row_dimensions[r].height = h
        if bg:
            x.fill = fill(bg)
    for i, (t, w) in enumerate((("Date", 13), ("RGP No", 13), ("Particulars", 58), ("Type", 10), ("Debit (Rs)", 15), ("Credit (Rs)", 15), ("Balance (Rs)", 17)), 1):
        x = ws.cell(7, i, t); x.font = F(size=10, bold=True, color="FFFFFF"); x.fill = fill("8E3B2A"); x.border = bx
        x.alignment = Alignment(horizontal="center", vertical="center"); ws.column_dimensions["ABCDEFG"[i - 1]].width = w
    out = [(None, "", "Opening Balance", "", None, None, L["opening"])]
    for k, e in enumerate(L["rows"]):
        r = 9 + k
        out.append((e["date"], e["no"], e["txt"], e["type"], e["dr"] or None, e["cr"] or None, f"=G{r - 1}+N(E{r})-N(F{r})"))
    last = 8 + len(L["rows"])
    out.append((None, "", "Total", "", f"=SUM(E8:E{last})", f"=SUM(F8:F{last})", None))
    out.append((None, "", "Closing Balance", "", None, None, f"=G{last}"))
    for k, vals in enumerate(out):
        r = 8 + k; bold = k == 0 or k >= len(out) - 2
        for i, v in enumerate(vals, 1):
            x = ws.cell(r, i, v); x.font = F(size=10, bold=bold); x.border = bx
            if i in (2, 3, 4) and v:
                x.data_type = "s"
            x.alignment = Alignment(vertical="center", wrap_text=i == 3, horizontal="center" if i in (1, 2, 4) else None)
            if i == 1:
                x.number_format = "dd-mm-yyyy"
            if i in (5, 6):
                x.number_format = "#,##0.00"
            if i == 7:
                x.number_format = '#,##0.00" Dr";#,##0.00" Cr";0.00'
            if bold:
                x.fill = fill("EEF5F0" if k == 0 else "F6E3DE")
        _xl_wrap_row(ws, r, [(3, 58)])
    ws.cell(9 + len(out), 1, "Dr = party se lena hai, Cr = party ka jama hai.").font = F(size=9, color="666666")
    ws.freeze_panes = "A8"; ws.sheet_view.showGridLines = False
    ws.page_setup.paperSize = ws.PAPERSIZE_A4; ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.print_title_rows = "7:7"
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

# ---- ledger ka signed link (party bina password sirf apna yahi khaata dekh sakti hai) ----
def _led_sig(tok):
    return base64.urlsafe_b64encode(hmac.new(_qr_secret() + b"/ledger/" + TABLE.encode() + b"/", tok.encode(), hashlib.sha256).digest()[:15]).decode()

def report_link(kind, vals):
    """kind: lg = ledger, cr = consignment. Laptop ka data internet par nahi hota, isliye wahan link nahi."""
    if not _sb():
        return ""
    exp = ist_today() + dt.timedelta(days=LINK_DAYS)
    tok = base64.urlsafe_b64encode(json.dumps(vals + [cur_scope() or "", str(exp)], ensure_ascii=False).encode()).decode().rstrip("=")
    return f"{app_url() or LIVE_URL}/?{kind}={tok}&s={_led_sig(tok if kind == 'lg' else kind + ':' + tok)}"

def report_open(kind, tok, sig):
    """Sahi aur chalu link ho to uski values, warna None."""
    tok = str(tok)
    if not hmac.compare_digest(str(sig).encode(), _led_sig(tok if kind == "lg" else kind + ":" + tok).encode()):
        return None
    vals = json.loads(base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4)))
    return vals[:-1] if ist_today() <= dt.date.fromisoformat(vals[-1]) else None

def ledger_link(L, every):
    return report_link("lg", [L["party"], str(L["from"]), str(L["to"]), int(every)])

def ledger_from_link(tok, sig):
    v = report_open("lg", tok, sig)
    if not v:
        return None
    st.session_state["_view_scope"] = (v[4] if len(v) > 4 else "") or None
    return ledger_make(v[0], dt.date.fromisoformat(v[1]), dt.date.fromisoformat(v[2]), bool(v[3]))

def ledger_table(L):
    t = [{"Date": "", "RGP No": "", "Particulars": "Opening Balance", "Type": "", "Debit": "", "Credit": "", "Balance": drcr(L["opening"])}]
    t += [{"Date": e["date"].strftime("%d-%m-%Y"), "RGP No": e["no"], "Particulars": e["txt"], "Type": e["type"], "Debit": inr(e["dr"]) if e["dr"] else "",
           "Credit": inr(e["cr"]) if e["cr"] else "", "Balance": drcr(e["bal"])} for e in L["rows"]]
    t.append({"Date": "", "RGP No": "", "Particulars": "Closing Balance", "Type": "", "Debit": inr(L["dr"]), "Credit": inr(L["cr"]), "Balance": drcr(L["closing"])})
    st.dataframe(pd.DataFrame(t), hide_index=True, use_container_width=True)

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

def wa_phone(raw):
    """'98765 43210 / 91...' mein se pehla sahi number, 91 ke saath; na mile to khaali."""
    for part in re.split(r"[,/;]| {2,}", str(raw or "")):
        n = re.sub(r"\D", "", part).lstrip("0")
        if len(n) == 10:
            return "91" + n
        if 11 <= len(n) <= 15:
            return n
    return ""

def wa_file_button(pdf, xls, name, url):
    """Ek click: PDF + Excel download, aur party ki WhatsApp Web chat khulti hai (file 📎 se lagani hoti hai)."""
    import streamlit.components.v1 as components
    j = lambda x: json.dumps(x).replace("<", "\\u003c")
    files = [[name + ".pdf", "application/pdf", base64.b64encode(pdf).decode()], [name + ".xlsx", XLSX_MIME, base64.b64encode(xls).decode()]]
    components.html(f"""<style>body{{margin:0;font-family:"Source Sans Pro",sans-serif}}
button{{width:100%;height:42px;border-radius:8px;border:1px solid #1B5E3A;background:#fff;font-size:15px;cursor:pointer;color:#1B5E3A}}</style>
<button id="b">📎 PDF + Excel download karke WhatsApp Web kholein</button>
<script>const F = {j(files)}, U = {j(url)};
document.getElementById("b").onclick = function () {{
  window.open(U, "_blank");
  F.forEach(function (f, n) {{ setTimeout(function () {{
    const s = atob(f[2]), a = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) a[i] = s.charCodeAt(i);
    const l = document.createElement("a"); l.href = URL.createObjectURL(new Blob([a], {{type: f[1]}})); l.download = f[0];
    document.body.appendChild(l); l.click(); l.remove(); }}, n * 700); }});
}};</script>""", height=46)

def samay_pick(p):
    """Daily / Weekly / Monthly / apni dates -> (kab se, kab tak) ya None"""
    today = ist_today()
    mode = st.radio("Kis samay ka?", ["Daily", "Weekly", "Monthly", "Apni dates"], index=2, horizontal=True, key=p + "mode")
    if mode == "Daily":
        d1 = d2 = st.date_input("Date", value=today, format="DD-MM-YYYY", key=p + "day")
    elif mode == "Weekly":
        mon = today - dt.timedelta(days=today.weekday())
        d1 = st.selectbox("Hafta (Somvaar se Ravivaar)", [mon - dt.timedelta(weeks=i) for i in range(53)], key=p + "week",
                          format_func=lambda x: f"{x.strftime('%d-%m-%Y')} se {(x + dt.timedelta(days=6)).strftime('%d-%m-%Y')}")
        d2 = d1 + dt.timedelta(days=6)
    elif mode == "Monthly":
        ms = _months(dt.date(today.year - 2, today.month, 1), today)[::-1]
        d1 = st.selectbox("Mahina", ms, key=p + "month", format_func=lambda x: x.strftime("%B %Y"))
        d2 = (d1 + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
    else:
        a, b = st.columns(2)
        d1 = a.date_input("Kab se", value=today.replace(day=1), format="DD-MM-YYYY", key=p + "from")
        d2 = b.date_input("Kab tak", value=today, format="DD-MM-YYYY", key=p + "to")
        if d2 < d1:
            st.error("'Kab tak' ki date 'Kab se' ke baad honi chahiye."); return None
    return d1, d2

def wa_ui(p, pk, party, rows, msg, link, pdf, xls, name):
    """Report party ke WhatsApp par: online link ke saath, ya file khud lagakar."""
    ss = st.session_state
    st.markdown("#### 📲 WhatsApp par bhejein")
    mob = party_rec(party).get("mob") or next((r[w + "_mob"] for r in rows for w in WHO if _pkey(r.get(w)) == pk and r.get(w + "_mob")), "")
    if ss.get(p + "mob_for") != pk or p + "mob" not in ss:
        ss[p + "mob"], ss[p + "mob_for"] = mob, pk
    ph = wa_phone(st.text_input("Party ka WhatsApp number", key=p + "mob", placeholder="9876543210"))
    if not ph:
        st.warning("Sahi WhatsApp number daalein (10 ank)."); return
    url = lambda t: f"https://web.whatsapp.com/send?phone={ph}&text={quote(t)}"
    if link:
        full = msg + f"\n\nPDF aur Excel yahan se download karein:\n{link}"
        a, b = st.columns(2)
        a.link_button("💻 WhatsApp Web par bhejein", url(full), type="primary", use_container_width=True)
        b.link_button("📱 Mobile WhatsApp se bhejein", f"https://wa.me/{ph}?text={quote(full)}", use_container_width=True)
        st.caption(f"Party ki chat message ke saath khulegi, bas Send dabayein. Party link se PDF aur Excel dono download kar legi (link {LINK_DAYS} din chalega, sirf isi report ka).")
    wa_file_button(pdf, xls, name, url(msg))
    st.caption("File khud lagani ho to: ye button dono file download karke chat kholta hai. Phir WhatsApp mein 📎 > Document se file chunein, ya Downloads se kheench kar chat mein chhod dein.")

def _pay_save_cb(party):
    ss = st.session_state
    amt = num(ss.get("pay_amt"))
    if amt <= 0:
        ss["ldmsg"] = ("error", "Rakam daalein."); return
    rec = {"party": party, "date": str(ss["pay_date"]), "amount": f"{amt:.2f}", "kind": "due" if ss["pay_kind"].startswith("Purana") else "pay",
           "mode": ss["pay_mode"], "note": str(ss.get("pay_note", "")).strip(), "br": (ss.get("pay_br") if cur_scope() is None else None) or my_branch(), "by": ss.get("uid", "")}
    try:
        import uuid
        old = next((p for p in pay_all() if p["id"] == ss.get("pay_edit")), None) if ss.get("pay_edit") else None
        if ss.get("pay_edit") and not old:
            raise RuntimeError("ye entry ab list mein nahi hai")
        if old and "pay_br" not in ss:
            rec["br"] = branch_of(old)
        kv_set(old["id"] if old else PAY_PRE + uuid.uuid4().hex, json.dumps(rec, ensure_ascii=False)); ss["pay_edit"] = None
        ss["pay_amt"] = ss["pay_note"] = ""
        ss["ldmsg"] = ("success", f"{party}: Rs {inr(amt)} ki entry ({dmy(rec['date'])}) save ho gayi.")
    except Exception as e:
        ss["ldmsg"] = ("error", f"Entry save nahi hui: {e}")


def _pay_clear():
    ss = st.session_state; ss["pay_edit"] = None; ss["pay_amt"] = ss["pay_note"] = ""

def _pay_edit_cb(p):
    ss = st.session_state; ss["pay_edit"] = p["id"]
    ss["pay_kind"] = PAY_KINDS[1] if p.get("kind") == "due" else PAY_KINDS[0]
    ss["pay_date"] = dt.date.fromisoformat(str(p["date"])); ss["pay_amt"] = f"{num(p['amount']):.2f}".rstrip("0").rstrip(".")
    ss["pay_mode"] = p.get("mode") if p.get("mode") in PAY_HOW else PAY_HOW[0]; ss["pay_note"] = p.get("note", "")
    if cur_scope() is None and len(branches()) > 1:
        ss["pay_br"], ss["pay_br_for"] = branch_of(p), _pkey(p.get("party"))

PAY_KINDS = ["Payment mila", "Purana bakaya (software se pehle ka)"]
PAY_HOW = ["Cash", "UPI", "Bank", "Cheque"]

def pay_ui(party, pk, pays):
    """Party se mila payment / purana bakaya likhna aur hatana."""
    ss = st.session_state; today = ist_today()
    st.markdown("#### 💰 Payment ki entry")
    if ss.get("pay_edit") and not any(p["id"] == ss["pay_edit"] and _pkey(p.get("party")) == pk for p in pays):
        ss["pay_edit"] = None      # doosri party khul gayi
    with st.expander("✏️ Entry badlein" if ss.get("pay_edit") else f"➕ {party} se mila payment / purana bakaya likhein", expanded=bool(ss.get("pay_edit"))):
        if ss.get("pay_edit"):
            st.button("✖️ Badalna chhodein", on_click=_pay_clear)
        ss.setdefault("pay_date", today)
        if cur_scope() is None and len(branches()) > 1:   # admin, sabhi branch
            if ss.get("pay_br_for") != pk or ss.get("pay_br") not in branches():
                ss["pay_br"], ss["pay_br_for"] = party_codes(pk)[0], pk
            st.selectbox("Kis branch ke khaate mein?", list(branches()), key="pay_br", format_func=branch_name)
        else:
            ss.pop("pay_br", None)
        with st.form("pay_form"):
            a, b = st.columns(2)
            a.selectbox("Kya likhna hai?", PAY_KINDS, key="pay_kind")
            b.date_input("Date", key="pay_date", format="DD-MM-YYYY")
            a.text_input("Rakam Rs.", key="pay_amt"); b.selectbox("Kaise mila", PAY_HOW, key="pay_mode")
            st.text_input("Note / Txn ID / Cheque No", key="pay_note")
            st.form_submit_button("💾 Badlav save karein" if ss.get("pay_edit") else "💾 Entry save karein", type="primary", use_container_width=True, on_click=_pay_save_cb, args=(party,))
        st.caption("LR mein likha Advance / Paid khaate mein apne aap aata hai, use yahan dobara na likhein.")
    mine = sorted([p for p in pays if _pkey(p.get("party")) == pk], key=lambda p: str(p.get("date")), reverse=True)
    if mine:
        st.markdown("**Likhi hui entries**")
        pick_table(pd.DataFrame([{"Date": dmy(p["date"]), "Kya": "Purana bakaya" if p.get("kind") == "due" else "Payment mila", "Rakam": inr(num(p["amount"])), "Kaise": p.get("mode", ""), "Note": p.get("note", ""), "Branch": branch_name(branch_of(p))} for p in mine]),
                   [{"e": (_pay_edit_cb, (p,)), "d": ("pay", p["id"])} for p in mine], "py_tbl"); st.caption(CLICK)

def ledger_page():
    ss = st.session_state
    st.subheader("📗 Party Ledger")
    if "ldmsg" in ss:
        kind, txt = ss.pop("ldmsg"); getattr(st, kind)(txt)
    try:
        rows, pays = lr_all(), pay_all()
    except Exception as e:
        st.error(f"Data nahi mil paya: {e}"); return
    role = st.radio("Kiska ledger?", ["Sender (Consignor)", "Receiver (Consignee)", "Bill To"], horizontal=True, key="ld_role")
    k = {"S": "consignor", "R": "consignee", "B": "billto"}[role[0]]
    names = {}
    for r in rows:
        for nm in [r.get(k)] + ([(r.get("bill") or {}).get("buyer")] if k == "billto" else []):
            if str(nm or "").strip():
                names.setdefault(_pkey(nm), str(nm).strip())
    if not names:
        st.info("Abhi is tarah ki koi party kisi saved LR mein nahi hai."); return
    if ss.get("ld_party") not in [None] + list(names):
        ss["ld_party"] = None
    pk = st.selectbox("Party chunein", sorted(names, key=lambda x: names[x].lower()), index=None, key="ld_party", format_func=names.get, placeholder="Naam type karke dhoondhein")
    per = samay_pick("ld_")
    if not per:
        return
    d1, d2 = per
    if not pk:
        return
    party = names[pk]
    every = st.checkbox("Jin LR ka bhada doosri party degi, wo bhi isi party ke khaate mein jodein", key="ld_every",
                        help="Bill bana ho to bhada bill wali party ka. Warna To Pay = Receiver, Paid = Sender, TBB = Bill To.")
    L = ledger_make(party, d1, d2, every, rows, pays)
    m = st.columns(4)
    for col_, t, v in zip(m, ("Opening", "Debit", "Credit", "Closing"), (drcr(L["opening"]), inr(L["dr"]), inr(L["cr"]), drcr(L["closing"]))):
        col_.caption(t); col_.markdown(f"**₹ {v}**")
    if L["other"]:
        st.info(f"{L['other']} LR ka bhada doosri party degi - wo list mein hain par is khaate ki rakam mein nahi judi.")
    ledger_table(L)
    pdf, xls, name = ledger_pdf(L), ledger_xlsx(L), led_name(L)
    a, b, c = st.columns(3)
    a.download_button("📄 PDF", pdf, file_name=name + ".pdf", mime="application/pdf", type="primary", use_container_width=True)
    b.download_button("📥 Excel", xls, file_name=name + ".xlsx", mime=XLSX_MIME, use_container_width=True)
    with c:
        print_button(pdf, "🖨️ Print", "pledger")

    msg = "\n".join([f"Namaste {party},", "", f"{cfg('COMPANY_NAME')} - aapka ledger", f"Period: {led_period(L)}", f"Opening: Rs {drcr(L['opening'])}",
                     f"Debit: Rs {inr(L['dr'])}", f"Credit: Rs {inr(L['cr'])}", f"*Closing Balance: Rs {drcr(L['closing'])}*"])
    wa_ui("ld_", pk, party, rows, msg, ledger_link(L, every), pdf, xls, name)

    pay_ui(party, pk, pays)

# ---------- 📦 CONSIGNMENT REPORT: ek client (Individual / Corporate) ke saare consignment; PDF, Excel, WhatsApp Web ----------
CTYPES = ["Corporate", "Individual"]

# ---- Details sharing protocol: kis client ko report mein kya dikhana hai ----
SHARE = [("sender", "Sender"), ("receiver", "Receiver"), ("goods", "Goods (maal)"), ("units", "Units"), ("weight", "Weight"), ("invoice", "Invoice No"),
         ("eway", "E-way Bill"), ("truck", "Truck No"), ("status", "Status"), ("payment", "Payment type"), ("amount", "Amount (bhada)")]
SHARE_K = [k for k, _ in SHARE]

def _share_set(v):
    return [k for k in SHARE_K if k in (v if isinstance(v, (list, tuple)) else str(v or "").split(","))]

def share_company():
    """Company ka apna niyam (Company Details page)."""
    return _share_set(cfg("REPORT_SHARE", "sender,receiver,goods,units,weight,invoice,eway,truck,status"))

def share_client(name, parties=None):
    """(kya dikhana hai, client ki apni setting hai ya nahi)"""
    r = (bill_parties() if parties is None else parties).get(_pkey(name)) or {}
    return (_share_set(r.get("share")), True) if isinstance(r.get("share"), list) else (share_company(), False)

def client_type(name, parties=None):
    """Parties page par chuna hua; na chuna ho to GST number wali party Corporate, baaki Individual."""
    r = (bill_parties() if parties is None else parties).get(_pkey(name)) or {}
    return r.get("ctype") if r.get("ctype") in CTYPES else "Corporate" if r.get("gstin") else "Individual"

def cons_status(r):
    if tnorm(r.get("truck")):
        return "Loaded " + dmy(load_day(r))
    return "Booked"

def cons_make(party, d1, d2, role="", show=None, rows=None):
    """role: consignor / consignee / billto, ya khaali = jisme bhi ye party ho. show: SHARE ke khane (None = client ki setting)."""
    rows = lr_all() if rows is None else rows
    show = share_client(party)[0] if show is None else _share_set(show)
    me, byno = _pkey(party), {_norm_no(r["lr_no"]): r for r in rows}
    out = [r for r in rows if _lr_date(r) and d1 <= _lr_date(r) <= d2 and any(_pkey(r.get(w)) == me for w in ([role] if role else WHO))]
    out.sort(key=lambda r: (_lr_date(r), r["lr_no"]))
    def amount(r):   # doosri party ka bhada is client ko nahi dikhta
        who, a, _ = lr_account(r, byno)
        return a if _pkey(who) == me else ""
    # (key, naam, PDF chaudai, kism, Excel chaudai, value)
    ALL = [("sn", "SN", 22, "c", 6, None), ("no", "RGP No", 48, "c", 12, lambda r: r["lr_no"]), ("date", "Date", 52, "c", 13, _lr_date),
           ("sender", "Sender", 98, "l", 28, lambda r: r["consignor"]), ("receiver", "Receiver", 98, "l", 28, lambda r: r["consignee"]),
           ("from", "From", 56, "l", 15, lambda r: r["frm"]), ("to", "To", 60, "l", 16, lambda r: r["to"]), ("goods", "Goods", 112, "l", 32, goods_txt),
           ("units", "Units", 32, "c", 8, lambda r: num(units_txt([r])) or ""), ("weight", "Weight", 46, "c", 12, wtxt), ("invoice", "Invoice No", 60, "c", 18, lambda r: r["invoice"]),
           ("eway", "E-way Bill", 66, "c", 18, lambda r: r["eway"]), ("truck", "Truck No", 60, "c", 15, lambda r: tnorm(r["truck"])), ("status", "Status", 52, "c", 13, cons_status),
           ("payment", "Payment", 50, "c", 11, lambda r: r["ftype"]), ("amount", "Amount Rs", 52, "r", 13, amount)]
    cols = [x for x in ALL if x[0] not in SHARE_K or x[0] in show]
    body = [[i if x[0] == "sn" else x[5](r) for x in cols] for i, r in enumerate(out, 1)]
    return {"party": party, "from": d1, "to": d2, "role": role, "show": show, "keys": [x[0] for x in cols], "heads": [x[1:4] for x in cols], "xw": [x[4] for x in cols],
            "rows": body, "n": len(out), "units": num(units_txt(out)), "kg": kg_txt(out), "loaded": sum(1 for r in out if tnorm(r["truck"])),
            "total": round(sum(num(amount(r)) for r in out), 2)}

def cons_name(C):
    return led_name(C).replace("Ledger_", "Consignment_", 1)

def cons_cell(v, kind=""):
    if kind == "r":
        return v if isinstance(v, str) else inr(v)
    return v.strftime("%d-%m-%Y") if isinstance(v, dt.date) else f"{v:g}" if isinstance(v, float) and v == int(v) else inr(v) if isinstance(v, float) else str(v)

def cons_total(C):
    if "tot" in C:
        return C["tot"]
    v = {"no": f"TOTAL ({C['n']})", "units": C["units"] or "", "weight": C["kg"], "amount": C["total"]}
    return [v.get(k, "") for k in C["keys"]]

def cons_pdf(C):
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    GREEN, SOFT = colors.HexColor("#1B5E3A"), colors.HexColor("#EEF5F0")
    def P(s, sz=7.6, al=0, col=colors.black, bold=False):
        f = indic(s) or ("Ari-B" if bold else "Ari")
        return Paragraph(esc(s), ParagraphStyle("p", fontName=f, fontSize=sz * (0.88 if indic(s) else 1), leading=sz * 1.22, alignment=al, textColor=col, shaping=1 if indic(s) else 0, splitLongWords=1))
    W = 814; AL = {"l": 0, "c": 1, "r": 2}
    who = led_who(C)
    el = [P(cfg("COMPANY_NAME"), 17, 1, colors.HexColor("#8E3B2A"), True), Spacer(1, 6), P(cfg("COMPANY_ADDRESS"), 8, 1), P(f"Mob: {cfg('MOBILES')}  |  Email: {cfg('EMAIL')}", 8, 1), Spacer(1, 5),
          Table([[P(C.get("title", "CONSIGNMENT REPORT"), 11, 1, colors.white, True)]], colWidths=[W], style=[("BACKGROUND", (0, 0), (-1, -1), GREEN), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]),
          Table([[[P(C["party"], 10.5, bold=True)] + ([P(who, 8)] if who else []), P("Period: " + led_period(C), 9, 2, bold=True)]], colWidths=[W * .66, W * .34],
                style=[("BOX", (0, 0), (-1, -1), .6, colors.grey), ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]), Spacer(1, 5)]
    hs = C["heads"]; k = W / sum(h[1] for h in hs)
    body = [[P(h[0], 7.6, 1, colors.white, True) for h in hs]] + [[P(cons_cell(v, h[2]), al=AL[h[2]]) for v, h in zip(r, hs)] for r in C["rows"]]
    body.append([P(cons_cell(v, h[2]), al=AL[h[2]], bold=True) for v, h in zip(cons_total(C), hs)])
    el.append(Table(body, colWidths=[h[1] * k for h in hs], repeatRows=1, style=TableStyle([
        ("GRID", (0, 0), (-1, -1), .5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), GREEN), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, SOFT]), ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#F6E3DE")),
        ("LEFTPADDING", (0, 0), (-1, -1), 2.5), ("RIGHTPADDING", (0, 0), (-1, -1), 2.5), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)])))
    el += [Spacer(1, 28), P("For " + cfg("COMPANY_NAME"), 9, 2, bold=True)]
    buf = io.BytesIO()
    def foot(c, doc):
        c.setFont("Ari", 7.5); c.drawRightString(824, 12, f"Page {doc.page}")
    SimpleDocTemplate(buf, pagesize=(842, 595), leftMargin=8, rightMargin=8, topMargin=16, bottomMargin=24, title=C.get("title", "CONSIGNMENT REPORT").title()).build(el, onFirstPage=foot, onLaterPages=foot)
    return buf.getvalue()

def cons_xlsx(C):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as GL
    thin = Side(style="thin", color="9E9E9E"); bx = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    fill = lambda c: PatternFill("solid", fgColor=c)
    hs = C["heads"]; n = len(hs); wb = Workbook(); ws = wb.active; ws.title = C.get("title", "Consignment Report").title()[:31]
    for r, (t, sz, col, bg, h) in enumerate(((cfg("COMPANY_NAME"), 16, "8E3B2A", None, 26), (cfg("COMPANY_ADDRESS"), 9.5, "333333", None, 18), (C.get("title", "CONSIGNMENT REPORT"), 12.5, "FFFFFF", "1B5E3A", 22),
                                             (f"{C['party']}     |     Period: {led_period(C)}", 11, "000000", "EEF5F0", 22), (led_who(C), 9.5, "333333", None, 18)), 1):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=n); x = ws.cell(r, 1, t); x.data_type = "s"; x.font = F(size=sz, bold=r not in (2, 5), color=col)
        x.alignment = Alignment(horizontal="center", vertical="center"); ws.row_dimensions[r].height = h
        if bg:
            x.fill = fill(bg)
    def put(r, vals, bold=False, bg=None, white=False):
        for i, v in enumerate(vals, 1):
            x = ws.cell(r, i, None if v == "" else v); x.font = F(size=10, bold=bold, color="FFFFFF" if white else "000000"); x.border = bx
            if isinstance(v, str) and v and not v.startswith("=SUM("):
                x.data_type = "s"
            x.alignment = Alignment(vertical="center", wrap_text=True, horizontal="center" if white or hs[i - 1][2] == "c" else None)
            x.number_format = "dd-mm-yyyy" if isinstance(v, dt.date) else "#,##0.00" if hs[i - 1][2] == "r" else "General"
            if bg:
                x.fill = fill(bg)
    put(7, [h[0] for h in hs], True, "8E3B2A", True); ws.row_dimensions[7].height = 24
    for i in range(n):
        ws.column_dimensions[GL(i + 1)].width = C["xw"][i]
    for k, r in enumerate(C["rows"]):
        put(8 + k, r); _xl_wrap_row(ws, 8 + k, [(i, w) for i, w in enumerate(C["xw"], 1) if w >= 18])
    t, e = cons_total(C), 7 + len(C["rows"])
    if C["rows"]:
        for i, key in enumerate(C["keys"]):
            if key in C.get("sum", ("units", "amount")):
                t[i] = f"=SUM({GL(i + 1)}8:{GL(i + 1)}{e})"
    put(e + 1, t, True, "F6E3DE")
    ws.freeze_panes = "A8"; ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape"; ws.page_setup.paperSize = ws.PAPERSIZE_A4; ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.print_title_rows = "7:7"
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def cons_table(C):
    st.dataframe(pd.DataFrame([[cons_cell(v, h[2]) for v, h in zip(r, C["heads"])] for r in C["rows"]] + [[cons_cell(v, h[2]) for v, h in zip(cons_total(C), C["heads"])]], columns=[h[0] for h in C["heads"]]), hide_index=True, use_container_width=True)

def cons_link(C):
    return report_link("cr", [C["party"], str(C["from"]), str(C["to"]), C["role"], C["show"]])

def cons_from_link(tok, sig):
    v = report_open("cr", tok, sig)
    if not v:
        return None
    st.session_state["_view_scope"] = (v[5] if len(v) > 5 else "") or None
    show = v[4] if isinstance(v[4], list) else SHARE_K if v[4] else SHARE_K[:-2]   # pehle bheje gaye link mein sirf amount ka haan / na tha
    return cons_make(v[0], dt.date.fromisoformat(v[1]), dt.date.fromisoformat(v[2]), v[3], show)

def cons_page():
    ss = st.session_state
    st.subheader("📦 Consignment Report")
    st.caption("Client chunein: us samay ke uske saare consignment ek report mein. PDF, Excel, Print, aur seedha client ke WhatsApp par.")
    try:
        rows, parties = lr_all(), bill_parties()
    except Exception as e:
        st.error(f"Data nahi mil paya: {e}"); return
    per = samay_pick("cr_")
    if not per:
        return
    d1, d2 = per
    a, b = st.columns(2)
    ty = a.radio("Client", ["Sabhi"] + CTYPES, horizontal=True, key="cr_type", help="GST number wali party Corporate maani jaati hai, baaki Individual. Parties page par badal sakte hain.")
    rl = b.selectbox("Client kis roop mein?", ["", "consignor", "consignee", "billto"], key="cr_role",
                     format_func={"": "Sender ya Receiver, dono", "consignor": "Sender (Consignor)", "consignee": "Receiver (Consignee)", "billto": "Bill To"}.get)
    names, cnt = {}, {}
    for r in rows:
        inn = bool(_lr_date(r)) and d1 <= _lr_date(r) <= d2
        for k in {_pkey(r.get(w)): r.get(w) for w in ([rl] if rl else WHO) if str(r.get(w) or "").strip()}.items():
            names.setdefault(k[0], str(k[1]).strip()); cnt[k[0]] = cnt.get(k[0], 0) + inn
    names = {k: n for k, n in names.items() if ty == "Sabhi" or client_type(n, parties) == ty}
    if not names:
        st.info("Is tarah ka koi client saved LR mein nahi hai."); return
    if ss.get("cr_party") not in [None] + list(names):
        ss["cr_party"] = None
    pk = st.selectbox("Client chunein", sorted(names, key=lambda k: (not cnt[k], names[k].lower())), index=None, key="cr_party", placeholder="Naam type karke dhoondhein",
                      format_func=lambda k: f"{names[k]}  |  {client_type(names[k], parties)}  |  {cnt[k]} consignment")
    if not pk:
        return
    show, own = share_client(names[pk], parties)
    if ss.get("cr_amt_for") != (pk, "amount" in show) or "cr_amt" not in ss:   # client badla: uski apni setting se shuru
        ss["cr_amt"], ss["cr_amt_for"] = "amount" in show, (pk, "amount" in show)
    amt = st.checkbox("Is report mein amount dikhayein", key="cr_amt", help="Shuruaat client ki setting se hoti hai, yahan sirf is baar ke liye badlega. Sirf un LR ka bhada dikhta hai jo yahi client deta hai.")
    if amt != ("amount" in show):
        st.warning("Amount is client ki setting se alag hai (sirf is report mein).")
        show = _share_set([k for k in show if k != "amount"] + (["amount"] if amt else []))
    hid = [t for k, t in SHARE if k not in show]
    st.caption(("Client ki apni setting" if own else "Company ka niyam") + " laga hai. " + ("Nahi dikhega: " + ", ".join(hid) + "." if hid else "Sab kuch dikhega.") + " Badalna ho to: Parties page.")
    C = cons_make(names[pk], d1, d2, rl, show, rows)
    if not C["n"]:
        st.info(f"{names[pk]} ka {led_period(C)} mein koi consignment nahi hai."); return
    for col_, t, v in zip(st.columns(4), ("Consignment", "Units", "Weight", "Truck mein loaded"), (C["n"], f"{C['units']:g}", C["kg"] or "-", f"{C['loaded']} / {C['n']}")):
        col_.caption(t); col_.markdown(f"**{v}**")
    cons_table(C)
    pdf, xls, name = cons_pdf(C), cons_xlsx(C), cons_name(C)
    a, b, c = st.columns(3)
    a.download_button("📄 PDF", pdf, file_name=name + ".pdf", mime="application/pdf", type="primary", use_container_width=True)
    b.download_button("📥 Excel", xls, file_name=name + ".xlsx", mime=XLSX_MIME, use_container_width=True)
    with c:
        print_button(pdf, "🖨️ Print", "pcons")
    msg = "\n".join([f"Namaste {C['party']},", "", f"{cfg('COMPANY_NAME')} - Consignment Report", f"Period: {led_period(C)}", f"Total consignment: {C['n']}"]
                    + ([f"Units: {C['units']:g}"] if C["units"] and "units" in show else []) + ([f"Weight: {C['kg']}"] if C["kg"] and "weight" in show else []) + ([f"Amount: Rs {inr(C['total'])}"] if amt else []))
    wa_ui("cr_", pk, C["party"], rows, msg, cons_link(C), pdf, xls, name)

# ---------- 💰 PARTY PAYMENT REPORT: kis party se kitna aaya, kitna baaki ----------
def pay_rows(rows, pays, d1, d2):
    """Har party ka hisab, ledger wale hi niyam se: open = d1 se pehle ka baaki, due = is samay ki rakam, got = is samay mila."""
    byno = {_norm_no(r["lr_no"]): r for r in rows}; out = {}
    def add(name, day, due=0.0, got=0.0, lr=0):
        if day > d2 or not str(name or "").strip():
            return
        g = out.setdefault(_pkey(name), {"name": str(name).strip(), "lr": 0, "open": 0.0, "due": 0.0, "got": 0.0, "last": None})
        if day < d1:
            g["open"] += due - got
        else:
            g["due"] += due; g["got"] += got; g["lr"] += lr
        if got and (g["last"] is None or day > g["last"]):
            g["last"] = day
    for r in rows:
        day = _lr_date(r)
        if day:
            who, amt, _ = lr_account(r, byno)
            add(who, day, amt, num(r.get("advance")) or (amt if r.get("ftype") == "Paid" else 0.0), 1)
    for p in pays:
        try:
            day = dt.date.fromisoformat(str(p.get("date")))
        except ValueError:
            continue
        a = num(p.get("amount"))
        add(p.get("party"), day, a if p.get("kind") == "due" else 0.0, 0.0 if p.get("kind") == "due" else a)
    for g in out.values():
        b = round(g["open"] + g["due"] - g["got"], 2)
        g.update(open=round(g["open"], 2), due=round(g["due"], 2), got=round(g["got"], 2), baki=max(b, 0.0), jama=max(-b, 0.0))
    return sorted(out.values(), key=lambda g: (-g["baki"], g["name"].lower()))

def pay_lr_rows(party, rows, pays, d2):
    """Ek party ki LR-wise vasooli. Payment sabse purane baaki mein pehle katta hai."""
    me, byno, L, pool = _pkey(party), {_norm_no(r["lr_no"]): r for r in rows}, [], 0.0
    for r in rows:
        day = _lr_date(r); who, amt, inv = lr_account(r, byno)
        if day and day <= d2 and _pkey(who) == me:
            got = num(r.get("advance")) or (amt if r.get("ftype") == "Paid" else 0.0)
            pool += max(got - amt, 0.0)
            L.append({"date": day, "no": r["lr_no"], "inv": inv, "txt": f"{r['frm']} - {r['to']}".strip(" -"), "type": r["ftype"], "due": amt, "got": min(got, amt), "o": 1})
    for p in pays:
        if _pkey(p.get("party")) == me and str(p.get("date")) <= str(d2):
            if p.get("kind") == "due":
                L.append({"date": dt.date.fromisoformat(p["date"]), "no": "", "inv": "", "txt": "Purana bakaya", "type": "", "due": num(p["amount"]), "got": 0.0, "o": 0})
            else:
                pool += num(p["amount"])
    L.sort(key=lambda x: (x["o"], x["date"], x["no"]))
    for x in L:
        a = min(pool, x["due"] - x["got"])
        if a > 0:
            x["got"] += a; pool -= a
        x["got"] = round(x["got"], 2); x["baki"] = round(x["due"] - x["got"], 2)
    return L, round(pool, 2)

def rep_table(title, party, d1, d2, period, cols, rows):
    """cols: (key, naam, PDF chaudai, kism, Excel chaudai). kism r = rupaye (jod aata hai), n = ginti (jod)."""
    tot = [round(sum(num(r[i]) for r in rows), 2) if c[3] in "rn" else f"TOTAL ({len(rows)})" if i == 1 else "" for i, c in enumerate(cols)]
    return {"title": title, "party": party, "from": d1, "to": d2, "period": period, "keys": [c[0] for c in cols], "heads": [(c[1], c[2], "c" if c[3] == "n" else c[3]) for c in cols],
            "xw": [c[4] for c in cols], "rows": rows, "tot": tot, "sum": [c[0] for c in cols if c[3] in "rn"]}

def rep_buttons(C, name, key):
    pdf = cons_pdf(C); a, b, c = st.columns(3)
    a.download_button("📄 PDF", pdf, file_name=name + ".pdf", mime="application/pdf", type="primary", use_container_width=True, key=key + "_pdf")
    b.download_button("📥 Excel", cons_xlsx(C), file_name=name + ".xlsx", mime=XLSX_MIME, use_container_width=True, key=key + "_xls")
    with c:
        print_button(pdf, "🖨️ Print", key)

def _pr_ledger_cb(pk, role):
    ss = st.session_state
    ss["page"], ss["ld_role"], ss["ld_party"] = "📗 Party Ledger", role, pk

def pay_page():
    ss = st.session_state
    st.subheader("💰 Party Payment Report")
    st.caption("Kis party se kitna aaya aur kitna baaki hai.")
    if "ldmsg" in ss:
        kind, txt = ss.pop("ldmsg"); getattr(st, kind)(txt)
    try:
        rows, pays, parties = lr_all(), pay_all(), bill_parties()
    except Exception as e:
        st.error(f"Data nahi mil paya: {e}"); return
    today = ist_today()
    full = st.radio("Hisab", ["Aaj tak ka poora", "Kisi samay ka (Daily / Weekly / Monthly)"], horizontal=True, key="pr_full", label_visibility="collapsed").startswith("Aaj")
    if full:
        d1, d2, period = dt.date(1900, 1, 1), today, f"Aaj tak ({today.strftime('%d-%m-%Y')})"
    else:
        per = samay_pick("pr_")
        if not per:
            return
        d1, d2 = per; period = led_period({"from": d1, "to": d2})
    G = pay_rows(rows, pays, d1, d2)
    if not G:
        st.info("Abhi koi LR ya payment nahi hai."); return
    tot = {k: sum(g[k] for g in G) for k in ("open", "due", "got", "baki", "jama")}
    ms = ([] if full else [("Pehle ka baaki", tot["open"])]) + [("Kul rakam", tot["due"]), ("Aaya", tot["got"]), ("Baaki", tot["baki"])] + ([("Zyada jama", tot["jama"])] if tot["jama"] else [])
    for col_, (t, v) in zip(st.columns(len(ms)), ms):
        col_.caption(t); col_.markdown(f"**₹ {inr(v)}**")
    a, b = st.columns(2)
    f = a.radio("Kaun si party?", ["Sabhi", "Baaki hai", "Poora mil gaya"], horizontal=True, key="pr_f")
    ty = b.radio("Client", ["Sabhi"] + CTYPES, horizontal=True, key="pr_type")
    sh = [g for g in G if (f == "Sabhi" or (g["baki"] > 0) == (f == "Baaki hai")) and (ty == "Sabhi" or client_type(g["name"], parties) == ty)
          and (full or g["open"] or g["due"] or g["got"])]
    cols = [("sn", "SN", 26, "c", 6), ("party", "Party", 190, "l", 34), ("mob", "Mobile", 76, "c", 16), ("lr", "LR", 34, "n", 8)] + ([] if full else [("open", "Pehle ka baaki", 82, "r", 16)]) + [
        ("due", "Kul rakam", 82, "r", 16), ("got", "Aaya", 82, "r", 16), ("baki", "Baaki", 82, "r", 16), ("jama", "Zyada jama", 70, "r", 14), ("last", "Aakhri payment", 66, "c", 15)]
    mob = lambda g: str((parties.get(_pkey(g["name"])) or {}).get("mob") or "")
    body = [[{"sn": i, "party": g["name"], "mob": mob(g), "last": g["last"] or ""}.get(c[0], g.get(c[0])) for c in cols] for i, g in enumerate(sh, 1)]
    if body:
        C = rep_table("PARTY PAYMENT REPORT", "Sabhi party" if f == "Sabhi" else f"Party: {f}", d1, d2, period, cols, body)
        cons_table(C); rep_buttons(C, f"Party_Payment_{d2.strftime('%d-%m-%Y')}", "prall")
    else:
        st.info("Is tarah ki koi party nahi hai.")
    st.markdown("#### 🔎 Ek party ka poora hisab")
    byk = {_pkey(g["name"]): g for g in G}
    if ss.get("pr_party") not in [None] + list(byk):
        ss["pr_party"] = None
    pk = st.selectbox("Party chunein", list(byk), index=None, key="pr_party", placeholder="Naam type karke dhoondhein",
                      format_func=lambda k: f"{byk[k]['name']}  |  Baaki ₹ {inr(byk[k]['baki'])}")
    if not pk:
        return
    party = byk[pk]["name"]
    L, left = pay_lr_rows(party, rows, pays, today)
    for col_, t, v in zip(st.columns(3), ("Kul rakam", "Aaya", "Baaki"), (sum(x["due"] for x in L), sum(x["got"] for x in L) + left, sum(x["baki"] for x in L))):
        col_.caption(t + " (aaj tak)"); col_.markdown(f"**₹ {inr(v)}**")
    if left:
        st.caption(f"₹ {inr(left)} zyada jama hai, agli LR mein apne aap katega.")
    only = st.checkbox("Sirf baaki wali LR", key="pr_only")
    lc = [("sn", "SN", 26, "c", 6), ("no", "RGP No", 60, "c", 14), ("date", "Date", 60, "c", 13), ("inv", "Bill No", 60, "c", 14), ("txt", "Kahan se - kahan", 180, "l", 34), ("type", "Payment", 50, "c", 11),
          ("due", "Rakam", 80, "r", 16), ("got", "Aaya", 80, "r", 16), ("baki", "Baaki", 80, "r", 16)]
    lb = [[i if c[0] == "sn" else x[c[0]] for c in lc] for i, x in enumerate([x for x in L if x["baki"] > 0 or not only], 1)]
    if lb:
        C = rep_table("PARTY PAYMENT - LR WISE", party, d1, today, f"Aaj tak ({today.strftime('%d-%m-%Y')})", lc, lb)
        cons_table(C); rep_buttons(C, led_name({"party": party, "from": today, "to": today}).replace("Ledger_", "Payment_", 1), "prone")
    else:
        st.info("Is party ka kuch baaki nahi hai." if only else "Is party ki koi LR nahi hai.")
    st.caption("Payment sabse purani baaki LR mein pehle katta hai. LR ka Advance aur 'Paid' LR mila hua gina jaata hai.")
    role = next((t for t, w in (("Sender (Consignor)", "consignor"), ("Receiver (Consignee)", "consignee"), ("Bill To", "billto")) if any(_pkey(r.get(w)) == pk for r in rows)),
                "Bill To" if any(_pkey((r.get("bill") or {}).get("buyer")) == pk for r in rows) else "")
    st.button("📗 Is party ka ledger kholein (WhatsApp par bhejne ke liye)", use_container_width=True, disabled=not role, on_click=_pr_ledger_cb, args=(pk, role))
    pay_ui(party, pk, pays)

# ---------- QR viewer: QR scan karne par LR / bill khulta hai (password ke bina, sirf signed link se) ----------
if "n" in st.query_params:
    _no, _ok = str(st.query_params["n"]), False
    if hmac.compare_digest(str(st.query_params.get("s", "")).encode(), _no_sig(_no).encode()):
        _d = lr_get(_no)
        if _d:
            _ok = True
            st.title("🚚 " + cfg("COMPANY_NAME")); st.subheader(f"RGP No: {_d['lr_no']}")
            _pdf = make_pdf(_d); _png = pdf_to_png(_pdf)
            if _png:
                st.image(_png, use_container_width=True)
            st.download_button("📄 LR PDF download karein", _pdf, file_name=pdf_name(_d), mime="application/pdf", use_container_width=True, type="primary")
    if not _ok:
        st.error("Ye LR link sahi nahi hai, ya ye LR ab maujood nahi hai.")
    st.stop()

if "lg" in st.query_params:   # party ko bheja gaya ledger link
    try:
        _L = ledger_from_link(str(st.query_params["lg"]), st.query_params.get("s", ""))
    except Exception:
        _L = None
    if _L:
        st.title("📗 " + cfg("COMPANY_NAME")); st.subheader(_L["party"])
        st.write(f"Period: {led_period(_L)}  |  **Closing Balance: Rs {drcr(_L['closing'])}**")
        ledger_table(_L)
        _c1, _c2 = st.columns(2)
        _c1.download_button("📄 PDF download karein", ledger_pdf(_L), file_name=led_name(_L) + ".pdf", mime="application/pdf", type="primary", use_container_width=True)
        _c2.download_button("📥 Excel download karein", ledger_xlsx(_L), file_name=led_name(_L) + ".xlsx", mime=XLSX_MIME, use_container_width=True)
    else:
        st.error("Ye ledger link sahi nahi hai ya purana ho gaya hai. Naya link mangwa lein.")
    st.stop()

if "cr" in st.query_params:   # client ko bheja gaya consignment report link
    try:
        _C = cons_from_link(str(st.query_params["cr"]), st.query_params.get("s", ""))
    except Exception:
        _C = None
    if _C:
        st.title("📦 " + cfg("COMPANY_NAME")); st.subheader(_C["party"])
        st.write(f"Consignment Report  |  Period: {led_period(_C)}  |  **{_C['n']} consignment**")
        cons_table(_C)
        _c1, _c2 = st.columns(2)
        _c1.download_button("📄 PDF download karein", cons_pdf(_C), file_name=cons_name(_C) + ".pdf", mime="application/pdf", type="primary", use_container_width=True)
        _c2.download_button("📥 Excel download karein", cons_xlsx(_C), file_name=cons_name(_C) + ".xlsx", mime=XLSX_MIME, use_container_width=True)
    else:
        st.error("Ye report link sahi nahi hai ya purana ho gaya hai. Naya link mangwa lein.")
    st.stop()

if "bill" in st.query_params:
    try:
        _d, _b = bill_from_token(str(st.query_params["bill"]))
        st.title("🧾 " + (cfg("COMPANY_NAME") or "Invoice"))
        st.subheader(f"Invoice No: {_b['inv_no']}  |  LR: {_d['lr_no']}")
        _pdf = make_bill_pdf(_d, _b)
        _png = pdf_to_png(_pdf)
        if _png:
            st.image(_png, use_container_width=True)
        st.download_button("📄 Bill PDF download karein", _pdf, file_name=bill_pdf_name(_d, _b), mime="application/pdf",
                           use_container_width=True, type="primary")
    except Exception:
        st.error("Ye bill link sahi nahi hai ya badal diya gaya hai. Nayi QR scan karein.")
    st.stop()
# ---------- UI ----------
@st.fragment
def party_block(who, pick=True):
    ss = st.session_state
    lab = WHO_LABEL[who]; tag = {"consignor": " (Consignor)", "consignee": " (Consignee)"}.get(who, "")
    names = party_names()
    if names:
        st.selectbox(f"📋 Saved {lab}{tag} chunein", names, index=None, key="pick_" + who,
                     placeholder="Naam type karke dhoondhein, ya neeche naya naam likhein", on_change=_party_pick_cb, args=(who,))
    a, b, c = st.columns([2, 1, 1])
    a.text_input(f"{lab} ka naam", key="f_" + who, on_change=_party_cb, args=(who,))
    b.text_input("Mobile", key=f"f_{who}_mob"); c.text_input("Mobile 2", key=f"f_{who}_mob2")
    st.text_input("Address", key=f"f_{who}_addr")
    a, b, c = st.columns(3)
    a.text_input("City", key=f"f_{who}_city")
    b.selectbox("State", [""] + list(GST_STATES), key=f"f_{who}_state", format_func=lambda k: GST_STATES.get(k, "-"))
    c.text_input("GST No", key=f"f_{who}_gst", on_change=_gst_cb, args=(who,), placeholder="na ho to khaali")
    g = str(ss.get(f"f_{who}_gst", "")).strip()
    if g and not GSTIN_RE.match(g):
        st.caption("⚠️ GST number sahi nahi lag raha (15 akshar, jaise 24ABCDE1234F1Z5)")
    _okp = all(str(st.session_state.get("f_" + _w) or "").strip() for _w in ("consignor", "consignee"))
    if not st.session_state.get("_pb_full") and st.session_state.get("_pb_okp") != _okp:
        st.session_state["_pb_okp"] = _okp
        st.rerun()   # dono party bhar gaye/khaali hue: poora page taaza (Save button chalu/band)
    st.session_state["_pb_okp"] = _okp

def form_dict():
    ss = st.session_state
    d = {k: str(ss.get("f_" + k, "") or "").strip() for k in KEYS}
    d["truck"] = tnorm(d["truck"])
    kind = ss["f_kind"]
    if kind != "Other":   # Bill To = Sender / Receiver
        src = "consignor" if kind == "Sender" else "consignee"
        d["billto"] = d[src]
        for f in PF:
            d[f"billto_{f}"] = d[f"{src}_{f}"]
    d["bill_kind"], d["ftype"], d["mode"], d["runit"], d["sign"] = kind, ss["f_ftype"], ss["f_mode"], ss["f_runit"], bool(ss["f_sign"])
    d["date"] = str(ss["f_date"] or dt.date.today()); d["load_date"] = str(ss["f_load_date"] or "")
    d["items"], d["docs"] = _rows(IT, ss["n_items"]), _rows(DC, ss["n_docs"])
    d["weight"], d["wunit"] = parse_wt(d["weight"])
    if is_admin():
        d["branch"] = ss.get("f_branch") or HO
    return finish(d)

# ---------- SOFTWARE_ACCESS (Secrets): "on" / "off" - poora software chalu ya band ----------
def access_on():
    """Secrets mein SOFTWARE_ACCESS na ho to chalu. off / false / no / 0 / band = band."""
    v = next((v for k, v in S.items() if str(k).strip().upper() == "SOFTWARE_ACCESS"), "on")
    return str(v).strip().lower() not in ("off", "false", "no", "0", "band", "stop", "disabled")

if not access_on():
    st.session_state["auth"] = False      # jo pehle se login hain wo bhi bahar
    _login_header(cfg("COMPANY_NAME") or "Voice LR")
    st.error("🔒 Software ka access abhi band hai.")
    st.info(str(S.get("ACCESS_MESSAGE") or "Dobara chalu karwane ke liye SSG Softech Solution se sampark karein: 9993199719"))
    st.caption("Aapka saara data surakshit hai.")
    st.stop()

login_gate()
st.session_state.pop("_view_scope", None)
user_bar()
init()
st.title("🚚 Rapid Group LR")
st.caption(cfg("COMPANY_NAME"))
st.title("🎤 बोलकर या फॉर्म भरकर LR बनाएं")
with st.expander("📲 Mobile par icon banayein – baar baar WhatsApp mein link na dhoondhein"):
    st.markdown(
        "Ek baar ye kar lein, phir mobile ki screen par software ka **icon** ban jayega. Us par tap karte hi software seedha khulega.\n\n"
        "**Android (Chrome):**\n"
        "1. Ye software **Chrome** mein kholein (WhatsApp ke andar khula ho to upar ⋮ dabakar **Open in Chrome** chunein).\n"
        "2. Chrome mein upar daayein **⋮ (teen dot)** dabayein.\n"
        "3. **Add to Home screen** (ya *Home screen par jodein*) dabayein, naam rakhein, phir **Add**.\n\n"
        "**iPhone (Safari):**\n"
        "1. Ye software **Safari** mein kholein.\n"
        "2. Neeche **Share ⬆️** button dabayein.\n"
        "3. **Add to Home Screen** chunkar **Add** dabayein.\n\n"
        "💡 Computer par: Chrome mein upar address bar ke paas ⭐ dabakar bookmark kar lein, ya ⋮ → *Cast, save and share* → **Install page as app**."
    )
# ---------- 💾 Backup / Restore (saara data ek file mein; password kabhi file mein nahi jaata) ----------
def _bk_skip(k):
    k = str(k or "")
    return k == globals().get("PW_ROW", "__APP_PASSWORD__") or "PASSWORD" in k.upper()

def _bk_sb_fetch(sb):
    import requests
    out, off = [], 0
    while True:
        r = requests.get(sb[0] + "/rest/v1/" + TABLE + f"?select=lr_no,data,updated&order=lr_no.asc&limit=1000&offset={off}", headers=sb[1], timeout=60)
        _chk(r)
        part = r.json()
        out += part; off += len(part)
        if len(part) < 1000:
            return out

def backup_make():
    """Saare LR, bill, party aur settings ek JSON dict mein."""
    out = {"app": "VoiceLR", "made": dt.datetime.now().isoformat(timespec="seconds"), "version": 1,
           "rows": [], "settings": {}, "parties": []}
    sb = _sb()
    if sb:
        for x in _bk_sb_fetch(sb):
            if not _bk_skip(x.get("lr_no")):
                out["rows"].append({"lr_no": x["lr_no"], "data": x.get("data") or "", "updated": x.get("updated") or ""})
    else:
        for d in lr_everyone():
            out["rows"].append({"lr_no": d["lr_no"], "data": json.dumps(lr_pack(d), ensure_ascii=False), "updated": d.get("_updated", "")})
    with db() as c:   # Company Details aur baaki settings
        try:
            for k, v in c.execute("select k, v from settings"):
                if not _bk_skip(k):
                    out["settings"][k] = v
        except Exception:
            pass
        try:
            out["parties"] = [r[0] for r in c.execute("select name from parties")]
        except Exception:
            pass
    return out

def backup_excel(bk):
    """Padhne layak Excel: LR sheet + Bills sheet (sirf dekhne/rakhne ke liye; restore JSON se hota hai)."""
    import io
    lrs, bills = [], []
    for x in bk["rows"]:
        if str(x["lr_no"]).startswith("__"):
            continue
        try:
            d = json.loads(x["data"])
        except Exception:
            continue
        try:
            pk, pg, ds = items_summary(d.get("items") or [])
        except Exception:
            pk, pg, ds = d.get("packages", ""), d.get("packing", ""), d.get("descr", "")
        lrs.append({"LR No": d.get("lr_no", ""), "Date": d.get("date", ""), "Consignor": d.get("consignor", ""),
                    "Consignee": d.get("consignee", ""), "From": d.get("frm", ""), "To": d.get("to", ""),
                    "Truck": d.get("truck", ""), "Packages": pk, "Packing": pg, "Description": ds,
                    "Weight": d.get("weight", ""), "Freight": d.get("freight", ""), "Advance": d.get("advance", ""),
                    "Pay Type": d.get("ftype", ""), "PO No": d.get("po_no", ""), "Bill No": (d.get("bill") or {}).get("inv_no", "")})
        b = d.get("bill")
        if b:
            bills.append({"Bill No": b.get("inv_no", ""), "Bill Date": b.get("inv_date", ""), "Party": b.get("buyer", ""),
                          "LR No": d.get("lr_no", ""), "Amount": b.get("amount", "") or d.get("freight", ""),
                          "Tax": b.get("tax", ""), "Remarks": b.get("remarks", "")})
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        pd.DataFrame(lrs or [{"LR No": ""}]).to_excel(w, sheet_name="LR", index=False)
        pd.DataFrame(bills or [{"Bill No": ""}]).to_excel(w, sheet_name="Bills", index=False)
    return buf.getvalue(), len(lrs), len(bills)

def backup_restore(bk):
    """Backup file ka data wapas daalta hai. Jo LR software mein abhi hain aur file mein nahi, wo nahi mitte."""
    rows = [x for x in bk.get("rows", []) if x.get("lr_no") and not _bk_skip(x.get("lr_no"))]
    n = 0
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        for i in range(0, len(rows), 500):
            part = [{"lr_no": x["lr_no"], "data": x["data"], "updated": x.get("updated") or "2000-01-01T00:00:00Z"} for x in rows[i:i + 500]]
            r = requests.post(sb[0] + "/rest/v1/" + TABLE + "?on_conflict=lr_no", headers=h, timeout=60, json=part)
            _chk(r)
        n = len([x for x in rows if not str(x["lr_no"]).startswith("__")])
    else:
        for x in rows:
            if str(x["lr_no"]).startswith("__"):
                kv_set(x["lr_no"], x["data"])
                continue
            try:
                d = json.loads(x["data"])
            except Exception:
                continue
            d.setdefault("lr_no", x["lr_no"])
            try:
                d["packages"], d["packing"], d["descr"] = items_summary(d.get("items") or [])
            except Exception:
                pass
            for k in ("consignor", "consignee"):
                d.setdefault(k, "")
            lr_save(d); n += 1
    with db() as c:
        for k, v in (bk.get("settings") or {}).items():
            if not _bk_skip(k):
                c.execute("insert or replace into settings values(?,?)", (k, v))
        for p in bk.get("parties") or []:
            try:
                c.execute("insert or ignore into parties values(?)", (p,))
            except Exception:
                pass
    st.cache_data.clear()
    return n

def backup_page():
    st.subheader("💾 Data Backup / Restore")
    if "is_super" in globals() and not is_super():
        st.warning("Backup / Restore sirf Super Admin kar sakta hai.")
        return
    try:
        where = storage_mode()
    except Exception:
        where = "Supabase (online)" if _sb() else "Is computer ki file"
    st.caption(f"Data abhi yahan hai: **{where}**. Hafte mein kam se kam ek baar backup download karke mobile / computer / Google Drive mein rakh lein.")
    st.markdown("#### 1️⃣ Backup download karein")
    if st.button("📦 Backup taiyaar karein", type="primary", key="bk_make"):
        try:
            with st.spinner("Saara data ikattha ho raha hai..."):
                bk = backup_make()
                st.session_state["_bk"] = (json.dumps(bk, ensure_ascii=False).encode("utf-8"), backup_excel(bk), bk["made"])
        except Exception as e:
            st.error(f"Backup nahi ban paya: {e}")
    if st.session_state.get("_bk"):
        js, (xl, n_lr, n_bill), made = st.session_state["_bk"]
        stamp = made[:16].replace(":", "-").replace("T", "_")
        st.success(f"Backup taiyaar ({made[:16].replace('T', ' ')}): **{n_lr} LR**, **{n_bill} Bill**.")
        a, b_ = st.columns(2)
        a.download_button("⬇️ Poora Backup (.json) – restore ke liye", js, f"VoiceLR_Backup_{stamp}.json", "application/json",
                          use_container_width=True, key="bk_dl_json")
        b_.download_button("⬇️ Excel (LR + Bills) – dekhne ke liye", xl, f"VoiceLR_Data_{stamp}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True, key="bk_dl_xl")
        st.caption("🔒 Password backup file mein nahi jaata. JSON file sambhal kar rakhein, isme aapka poora data hai.")
    st.divider()
    st.markdown("#### 2️⃣ Backup se data wapas laayein (Restore)")
    st.caption("Pehle liya hua **.json** backup chunein. File ke LR / Bill software mein wapas aa jayenge. Jo LR abhi software mein hain aur file mein nahi, wo nahi mitenge. Same LR number ho to file wala data lag jayega.")
    up = st.file_uploader("Backup file (.json)", type=["json"], key="bk_up")
    if up is not None:
        try:
            bk = json.loads(up.getvalue().decode("utf-8"))
            assert isinstance(bk, dict) and isinstance(bk.get("rows"), list)
        except Exception:
            st.error("Ye sahi backup file nahi hai. Isi software ka '📦 Backup' wala .json file chunein.")
            return
        n = len([x for x in bk["rows"] if not str(x.get("lr_no", "")).startswith("__")])
        nb = 0
        for x in bk["rows"]:
            try:
                nb += 1 if json.loads(x.get("data") or "{}").get("bill") else 0
            except Exception:
                pass
        st.info(f"File: {str(bk.get('made', ''))[:16].replace('T', ' ')} ka backup – **{n} LR**, **{nb} Bill**.")
        ok = st.checkbox("Haan, main is backup ka data software mein wapas daalna chahta hoon", key="bk_ok")
        if st.button("♻️ Restore karein", type="primary", disabled=not ok, key="bk_restore"):
            try:
                with st.spinner("Data wapas daala ja raha hai..."):
                    cnt = backup_restore(bk)
                st.success(f"✅ {cnt} LR wapas aa gaye. 'Saved LR' / 'Saved Bills' mein dekh lein.")
            except Exception as e:
                st.error(f"Restore nahi ho paya: {e}")

# ===================== TURANT DELETE + "WAPAS LAAYEIN" + HAR LINE MEIN EDIT / DELETE =====================
# Ek click = delete (kuch poochha nahi jaata). Usi page par "Wapas laayein" se entry jaisi thi waisi hi laut aati hai.
HAS_BTN = hasattr(st.column_config, "ButtonColumn")   # list ke andar button (naya Streamlit)
CLICK = "👉 Har line ke aakhir mein ✏️ Edit aur 🗑️ Delete hai (mobile par list ko side mein khiskayein)." if HAS_BTN else "👆 Line par click karein, neeche Edit aur Delete aayega."
_FULL = {"width": "stretch"} if tuple(int(x) for x in re.findall(r"\d+", st.__version__)[:2]) >= (1, 52) else {"use_container_width": True}

def _can_del():
    return True

def _row_url(sb):
    return sb[0] + "/rest/v1/" + TABLE

def _row_get(key):
    """Database ki ek poori line jaisi hai waisi (na ho to None)."""
    sb = _sb(); key = str(key)
    if sb:
        import requests
        r = requests.get(_row_url(sb), headers=sb[1], params={"select": "lr_no,data,updated", "lr_no": "eq." + key}, timeout=20)
        _chk(r); j = r.json()
        return j[0] if j else None
    with db() as c:
        if key.startswith("__"):
            r = c.execute("select v from settings where k=?", (key,)).fetchone()
            return {"data": r[0]} if r else None
        c.row_factory = sqlite3.Row
        r = c.execute("select * from lr where lr_no=?", (key,)).fetchone()
        return dict(r) if r else None

def _row_put(key, row):
    sb = _sb(); key = str(key)
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        _chk(requests.post(_row_url(sb), headers=h, params={"on_conflict": "lr_no"}, json={"lr_no": key, "data": row["data"], "updated": row["updated"]}, timeout=20))
        return
    with db() as c:
        if key.startswith("__"):
            c.execute("insert or replace into settings(k, v) values(?,?)", (key, row["data"]))
        else:
            ks = list(row)
            c.execute(f"insert or replace into lr({','.join(ks)}) values({','.join('?' * len(ks))})", [row[k] for k in ks])

def _row_del(key):
    sb = _sb(); key = str(key)
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "return=representation"
        r = requests.delete(_row_url(sb), headers=h, params={"lr_no": "eq." + key}, timeout=20)
        _chk(r)
        if not r.json():
            raise RuntimeError("Supabase ne entry nahi hatayi")
        return
    with db() as c:
        c.execute("delete from settings where k=?" if key.startswith("__") else "delete from lr where lr_no=?", (key,))

def _row_edit(ops, key, fn):
    """Line ka data badlo; purani line 'Wapas laayein' ke liye yaad rakho."""
    r = _row_get(key)
    if not r or not r.get("data"):
        raise RuntimeError(f"{key} nahi mila")
    ops.append((key, r)); d = json.loads(r["data"]); fn(d)
    n = dict(r, data=json.dumps(d, ensure_ascii=False))
    if not str(key).startswith("__"):
        n["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if _sb() else dt.datetime.now().isoformat(timespec="seconds")
    _row_put(key, n)

def _row_drop(ops, key):
    r = _row_get(key)
    if not r:
        raise RuntimeError("ye entry ab list mein nahi hai")
    ops.append((key, r)); _row_del(key)

def _undo_ops(ops):
    for o in reversed(ops):
        if callable(o):
            o()
        else:
            _row_put(*o)

def _fresh():
    """Delete / wapas ke baad har list taaza ho."""
    st.cache_data.clear()
    pass

def _all_lr():
    return lr_everyone()

def _bill_auto(ds):
    """Bill ke wo khaane jo LR se apne aap bharte hain."""
    if not ds:
        return {}
    uniq = lambda vs: ", ".join(dict.fromkeys(str(v) for v in vs if v)); nos = ", ".join(str(x["lr_no"]) for x in ds)
    return {"dn": nos, "disp_doc": nos, "dn_date": str(ds[0].get("date", "")), "vehicle": uniq(x.get("truck", "") for x in ds), "dest": uniq(x.get("to", "") for x in ds)}

def _bill_unlink(inv, lrs, ops):
    pass

def _bill_del(rows, main, ops):
    """Bill hatao. LR rehte hain."""
    n = _norm_no(main["lr_no"]); inv = str((main.get("bill") or {}).get("inv_no", ""))
    for x in rows:
        if _norm_no((x.get("billed_in") or {}).get("lr")) == n:
            _row_edit(ops, x["lr_no"], lambda d: d.pop("billed_in", None))
    _row_edit(ops, main["lr_no"], lambda d: d.pop("bill", None))
    _bill_unlink(inv, [], ops)
    return inv

def _trim(x):
    return f"{x:.2f}".rstrip("0").rstrip(".") if x else ""

def _bill_drop(rows, main, n, ops):
    """Kai LR wale bill se ek LR nikaalo; bill baaki LR ka bana rehta hai. Bill hi hat gaya to uska number lautata hai."""
    b = json.loads(json.dumps(main["bill"])); by = {_norm_no(x["lr_no"]): x for x in rows}; m = _norm_no(main["lr_no"])
    own = "rows" if b.get("rows") else "lines"
    ls = b["rows"] if own == "rows" else bill_lines(main, b)
    keep = [x for x in ls if _norm_no(x.get("lr_no")) != n]
    left = [by[k] for k in dict.fromkeys(_norm_no(x.get("lr_no")) for x in keep) if k in by and (k == m or not by[k].get("bill"))]
    if not keep or not left:
        return _bill_del(rows, main, ops)
    head = main if m != n else left[0]
    if own == "rows":
        b["rows"] = keep
    else:
        was = _bill_auto([by[_norm_no(x.get("lr_no"))] for x in ls if _norm_no(x.get("lr_no")) in by]); now = _bill_auto(left)
        for k, v in now.items():      # haath se badla hua mat chhedo
            if k in b and str(b.get(k) or "").strip().upper() == str(was.get(k) or "").strip().upper():
                b[k] = v
        b["lines"] = keep; b["lrs"] = [str(x.get("lr_no")) for x in keep]
        for k in ("rate", "runit", "descr", "hamali", "extra", "fr", "oth", "pickup"):
            if k in b:
                b[k] = keep[0].get(k, "")
        if "qty" in b:
            b["qty"] = keep[0].get("qty", "") if len(keep) == 1 else qty_total(keep)
        b["amount"] = _trim(round(sum(num(x.get("amount")) + sum(num(x.get(k)) for k in ()) for x in keep), 2))
    h = _norm_no(head["lr_no"])
    for x in [main] if h == m else left if own == "lines" else [head]:
        def fn(d, me=_norm_no(x["lr_no"]) == h):
            if me:
                d["bill"] = b; d.pop("billed_in", None)
            else:
                d.pop("bill", None); d["billed_in"] = {"inv_no": b.get("inv_no", ""), "lr": head["lr_no"]}
        _row_edit(ops, x["lr_no"], fn)
    return ""

def _lr_unlink(n, ops):
    """LR se judi payment / kharcha / challan ka link hatao. Paisa hisab mein rehta hai."""
    return ""

def _bill_of(rows, n):
    """LR n jis bill mein hai, us bill wali LR (ya None)."""
    d = next((x for x in rows if _norm_no(x["lr_no"]) == n), None) or {}
    if (d.get("bill") or {}).get("inv_no"):
        return d
    k = _norm_no((d.get("billed_in") or {}).get("lr"))
    return next((x for x in rows if x.get("bill") and ((k and _norm_no(x["lr_no"]) == k) or
                 any(_norm_no(y.get("lr_no")) == n for y in x["bill"].get("rows") or [] if isinstance(y, dict)))), None)

def _lr_del(no, ops):
    """Ek LR hatao; bill mein ho to bill se bhi nikal jaata hai (akela LR ho to bill bhi)."""
    n = _norm_no(no); d = next((x for x in lr_all() if _norm_no(x["lr_no"]) == n), None)
    if not d:
        raise RuntimeError("ye LR ab list mein nahi hai")
    rows = _all_lr(); more = ""
    me = _row_get(d["lr_no"])
    if not me:
        raise RuntimeError("ye LR ab list mein nahi hai")
    ops.append((d["lr_no"], me))
    main = _bill_of(rows, n)
    if main:
        inv = str(main["bill"].get("inv_no", ""))
        more = f" Uska Bill {inv} bhi delete ho gaya." if _bill_drop(rows, main, n, ops) else f" Bill {inv} ab baaki LR ka hai."
    more += _lr_unlink(n, ops) or ""
    _row_del(d["lr_no"])
    return more

def _party_del(k, ops):
    cs = [c for c in party_codes(k) if k in parties_of(c, True)]; nm = ""
    if not cs:
        raise RuntimeError("ye party ab list mein nahi hai")
    for c in cs:
        p = parties_of(c, True); rec = p.pop(k); nm = rec.get("name", k)
        def back(c=c, rec=rec):
            q = parties_of(c, True); q.setdefault(k, rec); parties_put(c, q)
        ops.append(back); parties_put(c, p)
    return f"Party {nm} delete ho gayi."

def _reg_del(v, ops):
    idx, no = v; rows = json.loads(kv_get(REG_KEY) or "[]")
    if not (0 <= idx < len(rows) and _norm_no(rows[idx].get("lr_no")) == _norm_no(no)):
        idx = next((i for i, r in enumerate(rows) if _norm_no(r.get("lr_no")) == _norm_no(no)), -1)
    if idx < 0:
        raise RuntimeError("ye entry ab register mein nahi hai")
    rec = rows.pop(idx); reg_manual_save(rows); st.session_state["rg_edit"] = None
    def back():
        rs = json.loads(kv_get(REG_KEY) or "[]"); rs.insert(min(idx, len(rs)), rec); reg_manual_save(rs)
    ops.append(back)
    return f"LR {rec.get('lr_no')} register se delete ho gayi."

def _undo_cb():
    ss = st.session_state; u = ss.pop("undo", None)
    if not u:
        return
    try:
        if u["lr"] and _row_get(u["lr"]):
            raise RuntimeError(f"LR {u['lr']} number se nayi LR ban chuki hai")
        _undo_ops(u["ops"]); ss["delmsg"] = ("success", "Wapas aa gaya.")
    except Exception as e:
        ss["undo"] = u; ss["delmsg"] = ("error", f"Wapas nahi aaya: {e}.")
    _fresh(); ss["_tbl_gen"] = ss.get("_tbl_gen", 0) + 1

def _delete_cb(kind, no):
    ss = st.session_state; ops = []; lr = ""
    try:
        if not _can_del():
            raise PermissionError("delete sirf Super Admin kar sakta hai")
        if kind == "bill":
            rows = _all_lr(); main = next((x for x in lr_all() if _norm_no(x["lr_no"]) == _norm_no(no) and x.get("bill")), None)
            if not main:
                raise RuntimeError("ye bill ab list mein nahi hai")
            msg = f"Bill {_bill_del(rows, main, ops)} delete ho gaya. Uske LR saved hain."
        elif kind == "party":
            msg = _party_del(no, ops)
            if ss.get("pt_pick") == no:
                ss["pt_pick"] = "__new__"; _pt_load_cb()
        elif kind == "reg":
            msg = _reg_del(no, ops)
        elif kind == "pay":
            if no not in [p["id"] for p in pay_all()]:
                raise PermissionError("ye entry aapki branch ki nahi hai")
            _row_drop(ops, no); msg = "Entry delete ho gayi."
        elif kind in ("user", "branch"):
            if not (cur_user() or {}).get("admin"):
                raise PermissionError("ye sirf Admin kar sakta hai")
            _kv_soft.clear(); us, B = users_get(), branches()
            if kind == "user":
                if no == ss.get("uid"):
                    raise RuntimeError("apni khud ki ID delete nahi kar sakte")
                rec = us.pop(no); users_put(us); msg = f"User {no} delete ho gaya. Uski banayi LR waise hi rahengi."
                def back():
                    _kv_soft.clear(); u = users_get(); u.setdefault(no, rec); users_put(u)
                ops.append(back); ss["us_pick"] = "__new__"; _us_load_cb()
            else:
                k = sum(branch_of(x) == no for x in lr_everyone() + pay_everyone() + reg_manual()); u = sum(x.get("branch") == no for x in us.values())
                if no == HO or k or u:
                    raise RuntimeError(f"is branch mein {k} LR / entry aur {u} user hain")
                rec = B.pop(no); kv_set(BRANCH_KEY, json.dumps(B, ensure_ascii=False)); msg = f"Branch {rec['name']} delete ho gayi."
                def back():
                    _kv_soft.clear(); b = branches(); b[no] = rec; kv_set(BRANCH_KEY, json.dumps(b, ensure_ascii=False))
                ops.append(back); ss["br_pick"] = "__new__"; _br_load_cb()
                if ss.get("adm_branch") == no:
                    ss["_adm_reset"] = True
        else:
            lr = str(no); msg = f"LR {no} delete ho gaya." + _lr_del(no, ops)
            if _norm_no(ss.get("edit_lr")) == _norm_no(no):
                reset_form()          # form mein khula tha - galti se dobara save na ho
    except Exception as e:
        try:   # beech mein ruka to jo badla tha use wapas karo
            _undo_ops(ops)
        except Exception:
            pass
        _fresh(); ss["delmsg"] = ("error", f"Delete nahi hua: {e}."); return
    _fresh()
    ss["undo"] = {"ops": ops, "msg": msg, "page": ss.get("page"), "lr": lr}
    ss["bill_lr"] = ss["b_for"] = None
    for k in ("b_pick", "lr_pick", "sb_pick", "b_open_no"):
        ss.pop(k, None)
    ss["lr_jump"] = ss["sb_jump"] = ""
    ss["_tbl_gen"] = ss.get("_tbl_gen", 0) + 1   # list ka purana selection hatao

def _del_msg():
    ss = st.session_state
    if "delmsg" in ss:
        k_, t_ = ss.pop("delmsg"); getattr(st, k_)(t_)
    u = ss.get("undo")
    if u and u["page"] != ss.get("page"):
        ss.pop("undo"); u = None
    if u:
        c1, c2 = st.columns([3, 1])
        c1.success("🗑️ " + u["msg"]); c2.button("↩️ Wapas laayein", key="undo_btn", on_click=_undo_cb, **_FULL)

def delete_ui(kind, no, label, note="", k=""):
    """Ek click = turant delete."""
    if _can_del():
        st.button(f"🗑️ {label} Delete karein", key=f"del_{kind}_{no}{k}", help=note or None, on_click=_delete_cb, args=(kind, no), **_FULL)

def _tbl_sig(df):
    """List badalte hi purana click hat jaaye - warna wahi line number doosri entry par lag jaata."""
    return f"{hashlib.md5(df.to_csv(index=False).encode('utf-8')).hexdigest()[:12]}_{st.session_state.get('_tbl_gen', 0)}"

def _click_wins(sel, jump, last):
    """List mein nayi line par click hua to upar likha purana number hata do."""
    ss = st.session_state
    if sel and sel != ss.get(last):
        ss[jump] = ""
    ss[last] = list(sel or [])

def _row_cb(ck, acts, which):
    c = st.session_state.get(ck)
    x = acts[c["row"]].get(which) if c and c["row"] < len(acts) else None
    if x and which == "d":
        _delete_cb(*x)
    elif x:
        x[0](*x[1])

def act_cols(df, acts, key):
    """Har line ke aakhir mein Edit aur Delete button. acts[i] = {"e": (function, args), "d": (kind, no)}, na ho to None."""
    sig = f"{key}_{_tbl_sig(df)}"
    if not HAS_BTN:
        return df, {}, sig
    df = df.copy(); cc = {}
    for w, h, lab in (("e", "Edit", "✏️ Edit"), ("d", "Delete", "🗑️ Delete")):
        if w == "d" and not _can_del() or not any(x and x.get(w) for x in acts):
            continue
        df[h] = [lab if x and x.get(w) else None for x in acts]
        cc[h] = st.column_config.ButtonColumn(h, width=92, type="secondary", key=f"{w}_{sig}", on_click=_row_cb, args=(f"{w}_{sig}", [x or {} for x in acts], w))
    return df, cc, sig

def pick_table(df, acts, key):
    acts = list(acts); d, cc, sig = act_cols(df, acts, key)
    if HAS_BTN:
        st.dataframe(d, hide_index=True, column_config=cc, key=sig, **_FULL)
        return
    try:      # purana Streamlit: chuni hui line ke button neeche
        ev = st.dataframe(d, hide_index=True, on_select="rerun", selection_mode="single-row", key=sig, **_FULL)
        s = list(ev.selection.rows) if ev is not None else []
    except TypeError:
        st.dataframe(d, hide_index=True, **_FULL); s = []
    x = acts[s[0]] if s and s[0] < len(acts) else None
    if x:
        c1, c2 = st.columns(2)
        if x.get("e"):
            c1.button("✏️ Edit", key="re_" + key, on_click=x["e"][0], args=x["e"][1], **_FULL)
        if x.get("d") and _can_del():
            c2.button("🗑️ Delete", key="rd_" + key, on_click=_delete_cb, args=x["d"], **_FULL)

def sel_table(df, acts, key):
    """Edit / Delete wali list jisme line par click karke bhi chun sakte hain. Chuni hui rows lautata hai."""
    st.caption(CLICK)
    try:
        d, cc, sig = act_cols(df, list(acts), key)
        ev = st.dataframe(d, hide_index=True, on_select="rerun", selection_mode="single-row", key=sig, column_config=cc, **_FULL)
        return list(ev.selection.rows) if ev is not None else []
    except TypeError:   # bahut purana Streamlit
        st.dataframe(df, hide_index=True, **_FULL)
        return []

def A_lr(r):
    return {"e": (edit_lr_cb, (r,)), "d": ("lr", str(r["lr_no"]))} if r else None

def A_bill(r):
    return {"e": (open_bill_cb, (r["lr_no"],)), "d": ("bill", str(r["lr_no"]))}

def _pt_edit_cb(k):
    ss = st.session_state; ss["pt_pick"] = k; _pt_load_cb()
    ss["delmsg"] = ("info", f"✏️ {ss.get('pt_name') or 'Party'}: neeche form mein khul gayi hai. Badalkar Save karein.")

def A_party(k):
    return {"e": (_pt_edit_cb, (k,)), "d": ("party", k)}

def _reg_edit_cb(r):
    ss = st.session_state; ss["rg_edit"] = r["idx"]
    try:
        ss["rg_date"] = dt.date.fromisoformat(r["date"])
    except ValueError:
        pass
    for k, f in (("rg_lr", "lr_no"), ("rg_cnor", "consignor"), ("rg_cnee", "consignee"), ("rg_frm", "frm"), ("rg_place_to", "to"), ("rg_truck", "truck")):
        ss[k] = str(r.get(f, "") or "")
    ss["delmsg"] = ("info", f"✏️ LR {r.get('lr_no')}: form mein khul gayi hai. Badalkar 'Badlav save karein' dabayein.")

def _reg_put(rows, new):
    """Edit chal raha ho to wahi entry badlo, warna nayi jodo."""
    ed = st.session_state.get("rg_edit")
    if ed is not None and 0 <= ed < len(rows):
        rows[ed] = {**rows[ed], **{k: v for k, v in new.items() if k not in ("branch", "br")}}
    else:
        rows.append(new)

def A_regs(rows):
    by = {_norm_no(x["lr_no"]): x for x in lr_all()}
    return [{"e": (_reg_edit_cb, (dict(r),)), "d": ("reg", (r["idx"], str(r["lr_no"])))} if r.get("src") == "Form" else A_lr(by.get(_norm_no(r["lr_no"]))) for r in rows]

def _us_edit_cb(k):
    st.session_state["us_pick"] = k; _us_load_cb()

def _br_edit_cb(k):
    st.session_state["br_pick"] = k; _br_load_cb()

# ===================== REPORTS: PDF + EXCEL =====================
# Har report wahi data dikhati hai jo software mein pehle se hai. table = {"title", "heads": [(naam, chaudai, kism)], "rows", "total"}
# kism: t = likha hua, d = date, c = beech mein, n = ginti, r = rakam. total = True ho to n / r ka jod neeche.
_XL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

def _rk_txt(v, k):
    if v is None or v == "":
        return ""
    if isinstance(v, dt.date):
        return v.strftime("%d-%m-%Y")
    if k == "r" and isinstance(v, (int, float)):
        return inr(v)
    if k == "n" and isinstance(v, (int, float)):
        return f"{v:,.3f}".rstrip("0").rstrip(".") if v % 1 else f"{int(v)}"
    return re.sub(r"\s*\n\s*", ", ", str(v)).replace("→", "-").replace("₹", "Rs ").replace("–", "-").replace("\u200b", "").strip()

def _rk_total(t):
    out = []
    for i, (_h, _w, k) in enumerate(t["heads"]):
        vs = [r[i] for r in t["rows"] if isinstance(r[i], (int, float))]
        out.append(round(sum(vs), 2) if k in "nr" and vs and _h not in t.get("nosum", ()) else "")
    if out and out[0] == "":
        out[0] = "TOTAL"
    return out

def _rk_head():
    g = lambda k: str(cfg(k) or "").strip()
    return g("COMPANY_NAME"), re.sub(r"\s*\n\s*", ", ", g("COMPANY_ADDRESS")), " | ".join(x for x in (f"GSTIN: {g('GSTIN')}" if g("GSTIN") else "", f"Mob: {g('MOBILES')}" if g("MOBILES") else "") if x)

def _rk_uni(items):
    """Hindi / Gujarati likhawat: har alag shabd-samuh ek chhote page par, font ek hi baar. items = [(html, chaudai, unchai)]"""
    try:
        import pymupdf as mu
    except ImportError:
        import fitz as mu
    buf = io.BytesIO(); wr = mu.DocumentWriter(buf)
    for h, w, ht in items:
        rc = mu.Rect(0, 0, w, ht + 2); dev = wr.begin_page(rc); t = mu.Story(h, user_css="body{margin:0;padding:0}", em=8); t.place(mu.Rect(0, 2, w, ht + 2)); t.draw(dev); wr.end_page()
    wr.close(); d = mu.open("pdf", buf.getvalue())
    return mu, d

@st.cache_data(ttl=900, max_entries=30, show_spinner=False)
def _rk_pdf(head, title, sub, tables, metrics):
    from html import escape
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas
    wide = max(sum(h[1] for h in t["heads"]) for t in tables) > 560
    W, H = (842, 595) if wide else (595, 842)
    M, SZ, LH = 24, 7.8, 10.2
    buf = io.BytesIO(); C = canvas.Canvas(buf, pagesize=(W, H)); C.setTitle(title); S_ = {"y": 0.0, "n": 0}; late, wm, lm = [], {}, {}
    DARK, SOFT, ZEB, LINE = (.17, .24, .36), (.88, .91, .95), (.97, .975, .985), (.72, .75, .8)
    def lat(s):
        if s not in lm:
            lm[s] = all(ord(ch) < 256 for ch in s)
        return lm[s]
    def tw(s, sz, b):
        k = (s, sz, b)
        if k not in wm:
            wm[k] = stringWidth(s, "Helvetica-Bold" if b else "Helvetica", sz) if lat(s) else len(s) * sz * .56
        return wm[k]
    def wrap(s, w, sz, b):
        if not s or tw(s, sz, b) <= w:
            return [s]
        out, cur = [], ""
        for word in s.split(" "):
            if tw((cur + " " + word).strip(), sz, b) <= w:
                cur = (cur + " " + word).strip(); continue
            if cur:
                out.append(cur)
            while tw(word, sz, b) > w and len(word) > 1:      # lamba shabd tod do
                k = len(word) - 1
                while k > 1 and tw(word[:k], sz, b) > w:
                    k -= 1
                out.append(word[:k]); word = word[k:]
            cur = word
        return out + ([cur] if cur else [])
    def put(x, y, w, lines, sz, b=False, al="l", col=(0, 0, 0)):
        """y = pehli line ka upar"""
        if all(map(lat, lines)):
            C.setFillColorRGB(*col); C.setFont("Helvetica-Bold" if b else "Helvetica", sz)
            for i, s in enumerate(lines):
                k = tw(s, sz, b); C.drawString(x if al == "l" else x + (w - k) / 2 if al == "c" else x + w - k, H - (y + sz + i * sz * 1.3), s)
        else:
            late.append((S_["n"] - 1, x, y - 1, (f'<p style="margin:0;font-family:sans-serif;font-size:{sz}px;line-height:1.15;{"font-weight:bold;" if b else ""}text-align:{dict(l="left", c="center", r="right")[al]};color:rgb({",".join(str(int(v * 255)) for v in col)})">{escape(" ".join(lines))}</p>', round(w, 1), round(len(lines) * sz * 1.35 + 6, 1))))
    def box(x, y, w, h, fill=None, line=LINE):
        C.setStrokeColorRGB(*line); C.setLineWidth(.5)
        if fill:
            C.setFillColorRGB(*fill)
        C.rect(x, H - y - h, w, h, stroke=1, fill=1 if fill else 0)
    def close():
        if S_["n"]:
            put(M, H - 20, W - 2 * M, [f"Page {S_['n']}"], 7, al="r", col=(.4, .4, .4)); put(M, H - 20, W - 2 * M, [title], 7, col=(.4, .4, .4)); C.showPage()
    def page():
        close(); S_["n"] += 1; S_["y"] = 22
    page()
    put(M, S_["y"], W - 2 * M, [head[0].upper()], 17, True, "c", DARK); S_["y"] += 24
    for s in head[1:]:
        if s:
            ls = wrap(s, W - 2 * M, 8, False); put(M, S_["y"], W - 2 * M, ls, 8, al="c"); S_["y"] += 11 * len(ls)
    S_["y"] += 5; box(M, S_["y"], W - 2 * M, 21, DARK, DARK)
    put(M + 7, S_["y"] + 4, (W - 2 * M) * .6, [title.upper()], 11, True, col=(1, 1, 1)); put(M + (W - 2 * M) * .5, S_["y"] + 5, (W - 2 * M) * .5 - 7, wrap(sub, (W - 2 * M) * .5 - 7, 9, True)[:1], 9, True, "r", (1, 1, 1)); S_["y"] += 27
    if metrics:
        w = (W - 2 * M) / len(metrics)
        for i, (a, v) in enumerate(metrics):
            box(M + i * w, S_["y"], w, 31, SOFT); put(M + i * w, S_["y"] + 4, w, [str(a)], 7.5, al="c"); put(M + i * w, S_["y"] + 14, w, [v if isinstance(v, str) else "Rs " + inr(v)], 11, True, "c", (.72, .1, .1) if not isinstance(v, str) and v < 0 else (0, 0, 0))
        S_["y"] += 38
    for t in tables:
        hs = t["heads"]; k = (W - 2 * M) / sum(h[1] for h in hs); ws = [h[1] * k for h in hs]; sz = SZ if k >= .8 else max(5.8, SZ * k / .8); lh = sz * 1.31      # bahut column = chhote akshar
        need = [tw("00-00-0000", sz, False) + 6.5 if h[2] == "d" else 0 for h in hs]; short = sum(max(0, n - w) for n, w in zip(need, ws)); free = sum(w for n, w, h in zip(need, ws, hs) if h[2] == "t") or 1      # date ek hi line mein
        ws = [max(n, w) if n else w - short * w / free if h[2] == "t" else w for n, w, h in zip(need, ws, hs)]; al = [dict(r="r", n="r", d="c", c="c").get(h[2], "l") for h in hs]
        def header():
            ls = [wrap(h[0], w - 5, sz, True) for h, w in zip(hs, ws)]; hh = max(map(len, ls)) * lh + 6; x = M
            for l_, w in zip(ls, ws):
                box(x, S_["y"], w, hh, DARK); put(x + 2.5, S_["y"] + 2.5, w - 5, l_, sz, True, "c", (1, 1, 1)); x += w
            S_["y"] += hh
        if S_["y"] > H - 95:
            page()
        if t.get("title"):
            put(M, S_["y"], W - 2 * M, [t["title"]], 10, True, col=DARK); S_["y"] += 16
        header()
        body = [(r, False) for r in t["rows"]] + ([(_rk_total(t), True)] if t.get("total") and t["rows"] else [])
        if not t["rows"]:
            put(M, S_["y"] + 5, W - 2 * M, ["Is samay mein koi entry nahi."], 8.5); S_["y"] += 20
        for n, (r, tot) in enumerate(body):
            ls = [wrap(_rk_txt(v, h[2]), w - 5, sz, tot) for v, h, w in zip(r, hs, ws)]; hh = max(max(map(len, ls)), 1) * lh + 4.5
            if S_["y"] + hh > H - 30:
                page(); header()
            x = M
            for i, (l_, w) in enumerate(zip(ls, ws)):
                box(x, S_["y"], w, hh, SOFT if tot else ZEB if n % 2 else None)
                put(x + 2.5, S_["y"] + 1.5, w - 5, l_, sz, tot, al[i], (.72, .1, .1) if hs[i][2] == "r" and isinstance(r[i], (int, float)) and r[i] < 0 else (0, 0, 0)); x += w
            S_["y"] += hh
        S_["y"] += 13
    close(); C.save()
    if not late:
        return buf.getvalue()
    uq = list(dict.fromkeys(x[3] for x in late)); mu, src = _rk_uni(uq); ix = {u: i for i, u in enumerate(uq)}; doc = mu.open("pdf", buf.getvalue())
    for pn, x, y, it in late:
        if ix[it] < src.page_count:
            doc[pn].show_pdf_page(mu.Rect(x, y, x + it[1], y + it[2] + 2), src, ix[it])
    try:
        doc.subset_fonts()
    except Exception:
        pass
    return doc.tobytes(garbage=3, deflate=True)

@st.cache_data(ttl=900, max_entries=30, show_spinner=False)
def _rk_xlsx(head, title, sub, tables, metrics):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as GL
    s_ = Side(style="thin", color="B5BBC6"); bx = Border(left=s_, right=s_, top=s_, bottom=s_); F = lambda **k: Font(name="Arial", **k)
    wb = Workbook(); wb.remove(wb.active); used = set()
    def text(c, v):
        c.value = v
        if isinstance(v, str):
            c.data_type = "s"      # naam formula na ban jaaye
    for t in tables:
        nm = re.sub(r"[\[\]:*?/\\']", " ", t.get("sheet") or t.get("title") or title)[:28].strip() or "Report"; b, i = nm, 2
        while nm.lower() in used:
            nm = f"{b[:25]} {i}"; i += 1
        used.add(nm.lower()); ws = wb.create_sheet(nm); hs = t["heads"]; nc = max(len(hs), 2)
        top = [(head[0].upper(), 15, True), (head[1], 9, False), (head[2], 9, False), (f"{title.upper()}   ({sub})" if sub else title.upper(), 11.5, True)] + ([(t["title"], 10.5, True)] if t.get("title") and t["title"].upper() != title.upper() else [])
        for r, (v, sz, bold) in enumerate(top, 1):
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=nc); c = ws.cell(r, 1); text(c, v); c.font = F(size=sz, bold=bold); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.row_dimensions[r].height = 24 if r == 1 else 17
        r0 = len(top) + 1
        for i, (h, w, _k) in enumerate(hs, 1):
            c = ws.cell(r0, i); text(c, h); c.font = F(size=10, bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="2B3D5C"); c.border = bx; c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.column_dimensions[GL(i)].width = max(9, w / 5.2)
        ws.row_dimensions[r0].height = 30
        n = r0
        for row in t["rows"]:
            n += 1
            for i, v in enumerate(row, 1):
                k = hs[i - 1][2]; c = ws.cell(n, i); text(c, None if v == "" else v); c.border = bx; c.font = F(size=10)
                c.alignment = Alignment(vertical="center", wrap_text=k == "t", horizontal="center" if k in "cd" else "right" if k in "nr" else None)
                c.number_format = {"r": "#,##0.00", "n": "#,##0.###", "d": "dd-mm-yyyy"}.get(k, "@")
                if k == "n" and isinstance(v, (int, float)) and not v % 1:
                    c.number_format = "#,##0"
        if t.get("total") and t["rows"]:
            for i, v in enumerate(_rk_total(t), 1):
                c = ws.cell(n + 1, i); c.border = bx; c.font = F(size=10, bold=True); c.fill = PatternFill("solid", fgColor="E1E7F0")
                if isinstance(v, (int, float)):
                    c.value = f"=SUM({GL(i)}{r0 + 1}:{GL(i)}{n})"; c.number_format = "#,##0.00" if hs[i - 1][2] == "r" else "#,##0.###" if v % 1 else "#,##0"
                elif v:
                    text(c, v)
        ws.freeze_panes = f"A{r0 + 1}"; ws.page_setup.paperSize = 9; ws.page_setup.orientation = "landscape" if len(hs) > 7 else "portrait"
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0; ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.print_title_rows = f"{r0}:{r0}"
        if t["rows"]:
            ws.auto_filter.ref = f"A{r0}:{GL(len(hs))}{n}"
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def rk_buttons(title, sub, tables, metrics=(), key="rk", xl=True):
    """PDF + Excel download button."""
    fn = re.sub(r"[\s\\/:*?\"<>|&%#.,()=]+", "_", f"{title}_{sub}").strip("_")[:90]; cs = st.columns(2) if xl else [st]
    a = (_rk_head(), title, sub, tables, tuple(metrics))
    try:
        cs[0].download_button("📄 PDF download karein", _rk_pdf(*a), file_name=fn + ".pdf", mime="application/pdf", type="primary", key=key + "_pdf", **_FULL)
    except Exception as e:
        cs[0].error(f"PDF nahi bani: {e}")
    if xl:
        cs[1].download_button("📥 Excel download karein", _rk_xlsx(*a), file_name=fn + ".xlsx", mime=_XL, key=key + "_xl", **_FULL)

def rk_show(title, sub, tables, metrics=(), key="rk"):
    """Report screen par + PDF / Excel button."""
    if metrics:
        for c, (n, v) in zip(st.columns(len(metrics)), metrics):
            c.metric(n, v if isinstance(v, str) else f"₹ {inr(v)}")
    rk_buttons(title, sub, tables, metrics, key)
    for i, t in enumerate(tables):
        if t.get("title"):
            st.markdown(f"**{t['title']}**")
        if not t["rows"]:
            st.info("Is samay mein koi entry nahi."); continue
        rows = t["rows"] + ([_rk_total(t)] if t.get("total") else [])
        st.dataframe(pd.DataFrame([[_rk_txt(v, h[2]) for v, h in zip(r, t["heads"])] for r in rows], columns=[h[0] for h in t["heads"]]), hide_index=True, key=f"{key}_{i}", **_FULL)

def rk_df_table(df, title="", total=True):
    """DataFrame se report table: number wale khaane = rakam."""
    hs = []
    for c in df.columns:
        num_ = pd.api.types.is_numeric_dtype(df[c]); ln = max([len(str(c))] + [min(len(_rk_txt(v, "r" if num_ else "t")), 34) for v in df[c]])
        hs.append((str(c), max(38, ln * 4.6), ("n" if pd.api.types.is_integer_dtype(df[c]) else "r") if num_ else "t"))
    return {"title": title, "nosum": ("Din",), "heads": hs, "rows": [[None if v is None or v != v else v.item() if hasattr(v, "item") else v for v in r] for r in df.itertuples(index=False)], "total": total and any(h[2] in "nr" for h in hs)}

def _rk_ft(r):
    return re.sub(r"[^a-z]", "", str(r.get("ftype") or "").lower())

def _rk_tot(r):
    return round(float(lr_total(r)), 2)

def _rk_got(r):
    """LR par mila paisa: advance; Paid LR = poora."""
    a = num(r.get("advance"))
    return max(a, _rk_tot(r)) if _rk_ft(r) in ("paid", "prepaid") else a

def _rk_goods(r):
    d = str(r.get("descr") or "").strip()
    return d or ", ".join(dict.fromkeys(str(i.get("descr") or "").strip() for i in r.get("items") or [] if str(i.get("descr") or "").strip()))

def _rk_pk(r):
    return sum(num(i.get("packages")) for i in r.get("items") or []) if r.get("items") else num(r.get("packages"))

def _rk_no(r):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", str(r.get("lr_no") or ""))]

def _rk_period(key, first="Is mahina", every=False):
    """(kab se, kab tak) - na bane to None"""
    today = dt.date.today(); fy0 = today.year - (today.month < 4)
    o = ["Is mahina", "Mahina chunein", "Financial year", "Apni dates"] + (["Shuru se aaj tak"] if every else [])
    m = st.radio("Kis samay ki report?", o, index=o.index(first), horizontal=True, key=key + "m")
    if m == "Is mahina":
        return today.replace(day=1), today
    if m == "Mahina chunein":
        ms = [dt.date(today.year + (today.month - 1 - k) // 12, (today.month - 1 - k) % 12 + 1, 1) for k in range(36)]
        a = st.selectbox("Mahina", ms, format_func=lambda x: x.strftime("%B %Y"), key=key + "mm")
        return a, dt.date(a.year + a.month // 12, a.month % 12 + 1, 1) - dt.timedelta(days=1)
    if m == "Financial year":
        y = st.selectbox("Financial year", [fy0 - k for k in range(5)], format_func=lambda y: f"{y}-{str(y + 1)[2:]}", key=key + "fy")
        return dt.date(y, 4, 1), dt.date(y + 1, 3, 31)
    if m == "Apni dates":
        c1, c2 = st.columns(2)
        a = c1.date_input("Kab se", value=today.replace(day=1), format="DD-MM-YYYY", key=key + "a"); z = c2.date_input("Kab tak", value=today, format="DD-MM-YYYY", key=key + "z")
        if z < a:
            st.error("'Kab tak' ki date 'Kab se' ke baad honi chahiye."); return None
        return a, z
    return dt.date(2000, 1, 1), dt.date(2100, 1, 1)

def _rk_sub(p):
    return "Shuru se aaj tak" if p[0].year == 2000 else f"{p[0]:%d-%m-%Y} se {p[1]:%d-%m-%Y}"

def _rk_iso(x):
    try:
        return dt.date.fromisoformat(str(x)[:10])
    except ValueError:
        return None

# ---------- LR list ----------
def _rk_nb(t):
    """Payment alag likha jaata hai, isliye LR list mein baaki nahi dikhate (sahi baaki: Ledger / Party baaki)."""
    if not True:
        return t
    ix = [i for i, h in enumerate(t["heads"]) if h[0] != "Baaki Rs"]
    return {**t, "heads": [("LR par mila Rs" if h[0] == "Mila Rs" else h[0], *h[1:]) for h in t["heads"] if h[0] != "Baaki Rs"], "rows": [[r[i] for i in ix] for r in t["rows"]]}

def rk_lr_table(rows, title="LR list"):
    return _rk_nb({"title": title, "total": True, "heads": [("Date", 54, "d"), ("LR No", 48, "t"), ("Consignor", 116, "t"), ("Consignee", 118, "t"), ("From", 62, "t"), ("To", 62, "t"), ("Truck", 66, "t"), ("Maal", 84, "t"), ("Pkgs", 34, "n"), ("Weight", 46, "t"),
            ("Bhada type", 42, "c"), ("Total Rs", 62, "r"), ("Mila Rs", 58, "r"), ("Baaki Rs", 62, "r")],
            "rows": [[_lr_date(r) or "", str(r["lr_no"]), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""), str(r.get("truck") or "").upper(), _rk_goods(r), _rk_pk(r), wtxt(r), str(r.get("ftype") or ""),
                      _rk_tot(r), _rk_got(r), round(_rk_tot(r) - _rk_got(r), 2)] for r in sorted(rows, key=lambda r: (_lr_date(r) or dt.date.max, _rk_no(r)))]})

def rk_lr_day(rows):
    by, bm = {}, {}
    for r in rows:
        d = _lr_date(r)
        if d:
            for g, k in ((by, d), (bm, d.replace(day=1))):
                x = g.setdefault(k, [0, 0.0, 0.0]); x[0] += 1; x[1] += _rk_tot(r); x[2] += _rk_got(r)
    H = lambda n, k: [(n, 90, k), ("LR", 50, "n"), ("Total Rs", 100, "r"), ("Mila Rs", 100, "r"), ("Baaki Rs", 100, "r")]
    f = lambda v: [v[0], round(v[1], 2), round(v[2], 2), round(v[1] - v[2], 2)]
    return [_rk_nb(t) for t in [{"title": "Month-wise", "total": True, "heads": H("Mahina", "t"), "rows": [[k.strftime("%B %Y")] + f(v) for k, v in sorted(bm.items())]},
            {"title": "Day-wise", "total": True, "heads": H("Date", "d"), "rows": [[k] + f(v) for k, v in sorted(by.items())]}]]

def rk_lr_pdf(rows, a, z, key="rklr"):
    """Purani LR report ke saath PDF button."""
    rk_buttons("LR Report", _rk_sub((a, z)), rk_lr_day(rows) + [rk_lr_table(rows)], (), key, xl=False)

def rk_reg_pdf(rows, period, key="rkreg"):
    rk_buttons("LR Register", period, [{"title": "", "heads": [("SN", 26, "n"), ("Date", 54, "d"), ("LR No", 56, "t"), ("Consignor", 150, "t"), ("Consignee", 150, "t"), ("From", 76, "t"), ("To", 76, "t"), ("Truck No", 74, "t")],
                "rows": [[i + 1, _rk_iso(r.get("date")) or str(r.get("date") or ""), str(r.get("lr_no", "")), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""), str(r.get("truck") or "").upper()] for i, r in enumerate(rows)]}], (), key, xl=False)

# ---------- Invoice report ----------
def _rk_calc(b):
    """(rakam GST ke bina, GST, GST kaun bharega, bill total)"""
    rate, _i, taxable, tax, grand = tax_calc(b); m = tax_mode(b.get("tax")); return round(taxable, 2), round(tax, 2) if m.startswith("FCM") else 0.0, "" if m == "NONE" or not rate else f"RCM {rate:g}%" if m.startswith("RCM") else f"{rate:g}%", round(grand, 2)

def _rk_blrs(r, b):
    return [str(x) for x in (b.get("lrs") or [y.get("lr_no") for y in b.get("rows") or b.get("lines") or [] if isinstance(y, dict)]) if str(x or "").strip()] or [str(r["lr_no"])]

def rk_invoice():
    st.subheader("🧾 Invoice Report")
    p = _rk_period("rki_")
    if not p:
        return
    rows = [(r, r["bill"], _rk_iso(r["bill"].get("inv_date")) or _lr_date(r)) for r in lr_all() if (r.get("bill") or {}).get("inv_no")]
    rows = sorted([x for x in rows if x[2] and p[0] <= x[2] <= p[1]], key=lambda x: (x[2], _rk_no({"lr_no": x[1]["inv_no"]})))
    ps = {}
    for _r, b, _d in rows:
        ps.setdefault(_pkey(b.get("buyer")), str(b.get("buyer") or "").strip())
    who = st.selectbox("Party", [""] + sorted(ps, key=lambda k: ps[k].lower()), key="rki_p", format_func=lambda k: ps.get(k, "Sabhi party"))
    if who:
        rows = [x for x in rows if _pkey(x[1].get("buyer")) == who]
    T, by, bm = [], {}, {}
    for r, b, d in rows:
        amt, gst, how, tot = _rk_calc(b); T.append([str(b["inv_no"]), d, str(b.get("buyer") or ""), str(b.get("buyer_gstin") or ""), ", ".join(_rk_blrs(r, b)), amt, gst, how, tot])
        for g, k in ((by, _pkey(b.get("buyer"))), (bm, d.replace(day=1))):
            x = g.setdefault(k, [0, 0.0, 0.0, 0.0]); x[0] += 1; x[1] += amt; x[2] += gst; x[3] += tot
    f = lambda v: [v[0]] + [round(y, 2) for y in v[1:]]
    H = [("Bill", 45, "n"), ("Rakam Rs", 90, "r"), ("GST Rs", 80, "r"), ("Bill Total Rs", 95, "r")]
    ts = [{"title": "Invoice list", "total": True, "heads": [("Invoice No", 66, "t"), ("Date", 54, "d"), ("Party (Bill to)", 150, "t"), ("GSTIN", 92, "t"), ("LR No", 96, "t"), ("Rakam Rs", 74, "r"), ("GST Rs", 62, "r"), ("GST", 58, "c"), ("Bill Total Rs", 78, "r")], "rows": T},
          {"title": "Party-wise", "total": True, "heads": [("Party", 220, "t")] + H, "rows": [[ps[k]] + f(v) for k, v in sorted(by.items(), key=lambda x: -x[1][3])]},
          {"title": "Month-wise", "total": True, "heads": [("Mahina", 220, "t")] + H, "rows": [[k.strftime("%B %Y")] + f(v) for k, v in sorted(bm.items())]}]
    rk_show("Invoice Report" + (f" - {ps[who]}" if who else ""), _rk_sub(p), ts if T else ts[:1], (("Kul bill", str(len(T))), ("Rakam (bina GST)", round(sum(x[5] for x in T), 2)), ("GST", round(sum(x[6] for x in T), 2)), ("Bill Total", round(sum(x[8] for x in T), 2))), "rki")
    if any(str(x[7]).startswith("RCM") for x in T):
        st.caption("RCM wala GST party khud bharti hai, isliye wo Bill Total mein nahi juda.")

# ---------- Truck-wise ----------
def _rk_trucks(r):
    """{key: naam}"""
    return {re.sub(r"[^A-Z0-9]", "", str(x).upper()): str(x).strip().upper() for x in [r.get("truck")] if re.sub(r"[^A-Z0-9]", "", str(x).upper())}

def rk_truck():
    st.subheader("🚛 Truck-wise Report")
    p = _rk_period("rkt_")
    if not p:
        return
    rows = [r for r in lr_all() if _lr_date(r) and p[0] <= _lr_date(r) <= p[1]]; g, nm = {}, {}
    for r in rows:
        for k, n in (_rk_trucks(r) or {"": "(truck nahi likha)"}).items():
            nm.setdefault(k, n); g.setdefault(k, []).append(r)
    tk = st.selectbox("Truck", ["*"] + sorted(k for k in g if k), key="rkt_t", format_func=lambda k: "Sabhi truck" if k == "*" else nm.get(k, k))
    if tk != "*" and tk in g:
        L = g[tk]; t = rk_lr_table(L, "")
        rk_show(f"Truck Report - {nm[tk]}", _rk_sub(p), [t], (("LR", str(len(L))), ("Total", round(sum(map(_rk_tot, L)), 2)), ("LR par mila", round(sum(map(_rk_got, L)), 2))), "rkt1"); return
    T = [[nm[k], len(v), _rk_pk_sum(v), ", ".join(dict.fromkeys(str(r.get("to") or "").strip() for r in v if r.get("to"))), max(map(_lr_date, v)), round(sum(map(_rk_tot, v)), 2), round(sum(map(_rk_got, v)), 2), round(sum(_rk_tot(r) - _rk_got(r) for r in v), 2)] for k, v in sorted(g.items(), key=lambda x: (x[0] == "", x[0]))]
    rk_show("Truck-wise Report", _rk_sub(p), [_rk_nb({"title": "", "sheet": "Truck-wise", "total": True, "heads": [("Truck", 84, "t"), ("LR", 34, "n"), ("Pkgs", 44, "n"), ("Kahan gaya", 170, "t"), ("Aakhri LR", 56, "d"), ("Total Rs", 74, "r"), ("Mila Rs", 74, "r"), ("Baaki Rs", 74, "r")], "rows": T})],
            (("Truck", str(len([k for k in g if k]))), ("LR", str(len(rows))), ("Total", round(sum(map(_rk_tot, rows)), 2))), "rkt")

def _rk_pk_sum(v):
    return round(sum(map(_rk_pk, v)), 2)

# ---------- Reports page ----------
def rep_center():
    R = {"📄 LR Report (day / month / LR list)": reports_page, "🧾 Invoice Report": rk_invoice, "🚛 Truck-wise Report": rk_truck}
    w = st.selectbox("📑 Kaunsi report chahiye?", list(R), key="rk_which") if len(R) > 1 else list(R)[0]
    st.caption('Party Ledger, Consignment aur Party Payment Report apne alag menu mein PDF + Excel ke saath hain.')
    R[w]()

MENU = ["Naya LR", "Saved LR", "🚛 Truck Report", "📦 Consignment Report", "🧾 Bill", "🗂️ Saved Bills", "🏢 Parties", "📗 Party Ledger", "💰 Party Payment Report", "📒 LR Register", "📊 Reports", "Company Details", "💾 Backup", "👥 Users / Branches", "🔐 Password"]
if not is_admin():   # ye page sirf admin ke
    MENU = [m for m in MENU if m not in ("Company Details", "💾 Backup", "👥 Users / Branches")]
if st.session_state.get("page") not in MENU:
    st.session_state["page"] = MENU[0]
if st.session_state.get("_open_bill_next"):
    open_bill_cb(st.session_state.pop("_open_bill_next"))
page = st.radio("Menu", MENU, horizontal=True, key="page", label_visibility="collapsed")
if page not in ("Naya LR", "🧾 Bill", "Company Details", "💾 Backup", "🔐 Password", "🚚 Challan", "Subscription"):   # list wale page chaude, taaki Edit / Delete dikhe
    st.markdown("<style>[data-testid='stMainBlockContainer'], .block-container {max-width: 1500px !important;}</style>", unsafe_allow_html=True)
if page != "📒 LR Register":
    st.session_state["rg_edit"] = None      # adhura badlav agli nayi entry par na lage
if page != "📗 Party Ledger":
    st.session_state["pay_edit"] = None
_del_msg()   # kisi bhi page par delete ka jawab

if page == "💾 Backup":
    backup_page()

if page == "🔐 Password":
    password_page()
if page == "👥 Users / Branches":
    users_page()
if page == "🚛 Truck Report":
    truck_page()
if page == "📦 Consignment Report":
    cons_page()
if page == "🧾 Bill":
    bill_page()
if page == "🗂️ Saved Bills":
    saved_bills_page()
if page == "🏢 Parties":
    parties_page()
if page == "📗 Party Ledger":
    ledger_page()
if page == "💰 Party Payment Report":
    pay_page()
if page == "📒 LR Register":
    register_page()
if page == "📊 Reports":
    rep_center()

if page == "Naya LR":
    ss = st.session_state
    if ss.get("edit_lr"):
        st.info(f"✏️ Edit mode: LR {ss['edit_lr']} - badlav karke Update dabayein.")
    _g = ss.get("audio_gen", 0)
    st.audio_input("🎤 Mic dabake bolein, phir rok dein", key=f"mic_{_g}")
    st.file_uploader("📁 Ya voice file upload karein (WhatsApp voice note, mp3, m4a, wav, ogg, opus)",
                     type=["wav", "mp3", "m4a", "aac", "ogg", "opus", "oga", "flac"], key=f"upl_{_g}")
    st.text_area("Ya yahan type karein / bola hua text edit karein", key="spoken", height=80)
    st.button("🤖 Form bharein", type="primary", use_container_width=True, on_click=do_fill)
    if "msg" in ss:
        kind, txt = ss.pop("msg"); getattr(st, kind)(txt)

    st.subheader("Parcel Booking (LR)")
    if is_admin() and len(branches()) > 1:
        st.selectbox("🏢 Ye LR kis branch ki hai?", list(branches()), key="f_branch", format_func=branch_name, on_change=_form_branch_cb)
    c1, c2 = st.columns(2)
    c1.text_input("RGP No.", key="f_lr_no")
    c2.date_input("Booking Date", key="f_date", format="DD-MM-YYYY")
    _no = _norm_no(ss["f_lr_no"])
    if _no and _no in lr_numbers() and _norm_no(ss.get("edit_lr")) != _no:
        st.warning(f"⚠️ LR {ss['f_lr_no'].strip()} pehle se ban chuki hai! Naya number daalein, ya purani LR badalni ho to 'Saved LR' se Edit karein.")
    c1, c2 = st.columns(2)
    _pl = place_names()
    for col_, k, lab in ((c1, "frm", "Source City (From)"), (c2, "to", "Destination City (To)")):
        if _pl:
            col_.selectbox(f"📋 Saved {lab}", _pl, index=None, key="pick_" + k, placeholder="Jagah type karke dhoondhein", on_change=_place_pick_cb, args=(k,))
        col_.text_input(lab, key="f_" + k)
    c1, c2, c3 = st.columns(3)
    c1.selectbox("Mode of Transport", MODES, key="f_mode", format_func=lambda x: x or "(khaali)")
    c2.text_input("Truck No.", key="f_truck", on_change=_truck_cb, placeholder="baad mein bhi bhar sakte hain",
                  help="Truck abhi tay na ho to khaali chhodein. Baad mein 'Truck Report' se kai LR ek saath truck mein chadha sakte hain.")
    c3.date_input("Loading Date", key="f_load_date", value=None, format="DD-MM-YYYY", help="Khaali ho to Booking Date maani jaayegi.")
    c1, c2 = st.columns(2)
    c1.text_input("Driver ka naam (LR par nahi chhapta)", key="f_driver"); c2.text_input("Driver mobile", key="f_driver_mob")

    st.session_state["_pb_full"] = True

    st.markdown("#### Sender"); party_block("consignor")
    st.markdown("#### Receiver"); party_block("consignee")
    st.session_state["_pb_full"] = False
    st.markdown("#### Bill To")
    st.radio("Bill kiske naam?", KINDS, key="f_kind", horizontal=True, format_func=KIND_LABEL.get, label_visibility="collapsed")
    if ss["f_kind"] == "Other":
        party_block("billto")

    st.markdown("#### Documents")
    for i in range(ss["n_docs"]):
        a, b, c, e = st.columns([1.1, 1.6, 1, 1.3])
        a.text_input("Invoice No", key=f"f_dinv_{i}"); b.text_input("Items", key=f"f_ditm_{i}")
        c.text_input("Value Rs.", key=f"f_dval_{i}"); e.text_input("Eway Bill No", key=f"f_dewb_{i}")
    a, b = st.columns(2)
    a.button("➕ Invoice jodein", use_container_width=True, on_click=_more, args=("n_docs", MAXD, 1), disabled=ss["n_docs"] >= MAXD)
    b.button("➖ Aakhri invoice hatayein", use_container_width=True, on_click=_more, args=("n_docs", MAXD, -1), disabled=ss["n_docs"] <= 1)

    st.markdown("#### Goods Declaration")
    for i in range(ss["n_items"]):
        a, b, c = st.columns([1.1, 2.6, 0.9])
        a.text_input("Item Type", key=f"f_ipack_{i}", placeholder="Box / Carton / Bori")
        b.text_input("Description (said to contain)", key=f"f_idesc_{i}")
        c.text_input("Total Units", key=f"f_ipk_{i}")
    a, b = st.columns(2)
    a.button("➕ Item jodein", use_container_width=True, on_click=_more, args=("n_items", MAXI, 1), disabled=ss["n_items"] >= MAXI)
    b.button("➖ Aakhri item hatayein", use_container_width=True, on_click=_more, args=("n_items", MAXI, -1), disabled=ss["n_items"] <= 1)
    r1, r2, r3 = st.columns(3)
    r1.text_input("Weight (LR par nahi chhapta)", key="f_weight", placeholder="500 KG / 2 MT / Fixed", on_change=_lr_rate_cb,
                  help="Truck Report aur Bill mein aata hai. Sirf number likha to KG maana jaayega.")
    r2.text_input("Rate Rs.", key="f_rate", on_change=_lr_rate_cb, help="Rate daalte hi Freight = Weight x Rate apne aap. Freight haath se bhi badal sakte hain.")
    r3.selectbox("Rate kis par", list(RATE_UNITS), key="f_runit", format_func=RATE_UNITS.get, on_change=_lr_rate_cb)

    st.markdown("#### Charges (Rs.)")
    for s_ in range(0, len(CHARGES), 4):
        for col_, (k, t) in zip(st.columns(4), CHARGES[s_:s_ + 4]):
            col_.text_input(t.title().replace("Pod", "POD"), key="f_" + k)
    c1, c2, c3 = st.columns(3)
    c1.selectbox("Payment Type", PAY, key="f_ftype"); c2.text_input("Advance Rs.", key="f_advance"); c3.text_input("Txn ID", key="f_txn")
    c1, c2 = st.columns(2)
    c1.text_input("Booked By", key="f_booked_by"); c2.text_input("Remark", key="f_remark")
    d = form_dict()
    st.write(f"**Total: Rs {money(lr_total(d), '0')}  |  Balance: Rs {money(lr_balance(d), '0')}**")
    if lr_balance(d) < 0:
        st.warning("⚠️ Advance, Total se zyada hai - check karein.")
    if os.path.exists(SIGN):
        st.checkbox("✍️ Digital signature lagayein", key="f_sign")
    copy_choice("ncopy_new")
    b1, b2, b3 = st.columns(3)
    sv = "💾 Update" if ss.get("edit_lr") else "💾 Save"
    pdf = make_pdf(d); fname = pdf_name(d)
    wa_to = cfg("WA_TO")
    if wa_ready() and wa_number(wa_to):
        st.checkbox(f"📲 PDF download karte hi WhatsApp par {wa_number(wa_to)} ko bhejein", value=True, key="wa_on")
    if wa_ready() and wa_number(wa_to) and ss.get("wa_on", True):
        summary = f"{d['lr_no']} | {d['frm']} se {d['to']} | {d['consignor']}"[:200]
        caption = f"RGP No: {d['lr_no']}\n{d['frm']} to {d['to']}\nSender: {d['consignor']}\nReceiver: {d['consignee']}\nTruck: {d['truck']}\nGoods: {goods_txt(d)}"
        b1.button(f"{sv} + 📄 PDF + WhatsApp", use_container_width=True, type="primary", key='dfr3259', on_click=_defer_cb, args=('dfr3259',))
        _run_defer('dfr3259', dl_cb, (d, pdf, fname, wa_to, caption, summary), dl=(pdf, fname))
    else:
        b1.button(f"{sv} + 📄 PDF", use_container_width=True, type="primary", key='dfr3262', on_click=_defer_cb, args=('dfr3262',))
        _run_defer('dfr3262', dl_cb, (d,), dl=(pdf, fname))
    b2.button(f"{sv} + 🖨️ Print", use_container_width=True, key='dfr3264', on_click=_defer_cb, args=('dfr3264',))
    _run_defer('dfr3264', save_print_cb, (d,))
    try:
        b3.download_button("🔳 QR (PNG)", qr_png(lr_qr_payload(d)), file_name=f"{d['lr_no']}_QR.png", mime="image/png", use_container_width=True)
    except Exception as e:
        b3.caption(f"QR nahi bana: {e}")
    if ss.pop("do_print_lr", False):
        st.caption("LR save ho gaya. Print window na khule (mobile par) to ye button dabayein:")
        print_button(pdf, "🖨️ LR Print karein", "plr", auto=True)
    if "msg2" in ss:
        kind, txt = ss.pop("msg2"); getattr(st, kind)(txt)
    st.button("🧾 Is LR ka Bill banayein", use_container_width=True, key='dfr3274', on_click=_defer_cb, args=('dfr3274',))
    _run_defer('dfr3274', bill_from_form_cb, (d,))
    st.button("➕ Naya LR (form saaf)", use_container_width=True, on_click=reset_form)
    with st.expander("👁️ LR ka preview"):
        _png = pdf_to_png(pdf)
        if _png:
            st.image(_png, use_container_width=True)


def _lr_table(df, acts):
    """List: line par click karke LR chunein; aakhri mein Edit / Delete."""
    st.caption("👇 List mein kisi bhi LR ki line par click karein, neeche uske Edit / Bill / Print button aa jayenge.")
    return sel_table(df, acts, "lr_table")


def _lr_pick_ui(shown, sel):
    """List click ya LR number se ek LR chunein; kuch na chuna ho to None."""
    _click_wins(sel, "lr_jump", "_lr_last")
    j1, _j2 = st.columns([3, 1])
    jn = j1.text_input("Ya LR number likhein", key="lr_jump", placeholder="LR number").strip().upper()
    if jn:
        hit = [i for i, r in enumerate(shown) if str(r.get("lr_no", "")).strip().upper() == jn]
        if hit:
            pick = hit[0]
        else:
            j1.caption("Ye LR number list mein nahi mila.")
            return None
    elif sel and sel[0] < len(shown):
        pick = sel[0]
    else:
        st.info("Upar list mein LR par click karein (ya LR number likhein).")
        return None
    r_ = shown[pick]
    st.markdown(f"**Chuna gaya LR: {r_.get('lr_no', '')}** | {r_.get('date', '')} | {r_.get('consignor', '')} ➜ {r_.get('consignee', '')}")
    return pick


if page == "Saved LR":
    st.caption("Storage: " + storage_mode())
    _see = sees_all_lr() and len(branches()) > 1
    _mine = lambda r: not _see or branch_of(r) == my_branch()     # doosri branch ki LR: sirf dekhna / print
    try:
        rows = lr_all()
        if _see:
            _bs = ["*", my_branch()] + [k for k in branches() if k != my_branch()]
            _b = st.selectbox("🏢 Kis branch ki LR?", _bs, key="sl_branch", format_func=lambda k: "Sabhi branch" if k == "*" else branch_name(k) + (" (meri branch)" if k == my_branch() else ""))
            rows = [r for r in lr_everyone() if _b == "*" or branch_of(r) == _b]
            st.caption("Doosri branch ki LR sirf dekh aur print kar sakte hain. Edit / Delete / Bill sirf apni branch ka hota hai.")
    except Exception as e:
        rows = []
        st.error(f"Saved LR nahi mil paye: {e}")
    if not rows:
        st.info("Abhi koi LR save nahi hua. PDF download karte hi LR apne aap save ho jaata hai.")
    else:
        q = st.text_input("🔎 Khojein (RGP number, party, mobile, truck, city, eway bill...)", key="lr_q").strip().lower()
        def _line(r):
            return " ".join(str(r.get(k, "")) for k in ("lr_no", "consignor", "consignee", "consignor_mob", "consignee_mob", "billto", "frm", "to", "truck", "invoice", "eway")).lower()
        shown = [r for r in rows if q in _line(r)] if q else rows
        def _dd(x):
            try:
                return dt.date.fromisoformat(str(x)).strftime("%d-%m-%Y")
            except ValueError:
                return str(x)
        _adm = _see or (is_admin() and len(branches()) > 1)
        df = pd.DataFrame([{"RGP No": r["lr_no"], **({"Branch": branch_name(branch_of(r)), "Kisne banayi": r.get("by", "")} if _adm else {}), "Date": _dd(r["date"]), "Sender": r["consignor"], "Receiver": r["consignee"],
                            "From": r["frm"], "To": r["to"], "Truck": r["truck"], "Units": r["packages"], "Weight": wtxt(r), "Payment": r["ftype"], "Total": money(lr_total(r)),
                            "Balance": money(lr_balance(r)), "Invoice": r["invoice"],
                            "Bill No": (r.get("bill") or r.get("billed_in") or {}).get("inv_no", "") if _mine(r) else ""} for r in shown])
        _sel_rows = _lr_table(df, [A_lr(r) if _mine(r) else None for r in shown])
        if shown:
            idx = _lr_pick_ui(shown, _sel_rows)
            if idx is not None:
                if _mine(shown[idx]):
                    e1, e2 = st.columns(2)
                    e1.button("✏️ Ye LR edit karein / PDF dobara banayein", type="primary", use_container_width=True,
                              on_click=edit_lr_cb, args=(shown[idx],))
                    e2.button("🧾 Bill dekhein" if (shown[idx].get("bill") or shown[idx].get("billed_in")) else "🧾 Is LR ka Bill banayein", use_container_width=True,
                              on_click=open_bill_cb, args=(shown[idx]["lr_no"],))
                    delete_ui("lr", shown[idx]["lr_no"], f"LR {shown[idx]['lr_no']}")
                else:
                    st.info(f"🔒 Ye LR {branch_name(branch_of(shown[idx]))} branch ki hai: sirf dekh aur print kar sakte hain.")
                copy_choice("ncopy_saved")
                p1, p2 = st.columns(2)
                with p1:
                    try:
                        print_button(make_pdf(shown[idx]), f"🖨️ LR {shown[idx]['lr_no']} Print", "slr")
                    except Exception as e:
                        st.caption(f"LR print nahi bana: {e}")
                with p2:
                    if shown[idx].get("bill") and _mine(shown[idx]):
                        try:
                            print_button(make_bill_pdf(shown[idx], shown[idx]["bill"]), f"🖨️ Bill {shown[idx]['bill'].get('inv_no', '')} Print", "sbill")
                        except Exception as e:
                            st.caption(f"Bill print nahi bana: {e}")
        else:
            st.warning("Koi LR nahi mila.")
        st.download_button("⬇️ Excel/CSV", df.to_csv(index=False).encode("utf-8-sig"), "lr_list.csv", "text/csv")


if page == "Company Details":
    st.caption("Ye details LR, Bill aur Excel mein chhapti hain. Badalkar Save karein.")
    FIELDS = [("COMPANY_NAME", "Company ka naam"), ("PAN", "PAN No"), ("GSTIN", "GST No"), ("ISO", "ISO"), ("IEC", "IEC"), ("UDYAM", "UDYAM No"),
              ("MOBILES", "Mobile numbers (comma se alag)"), ("EMAIL", "Email"), ("WEBSITE", "Website"),
              ("COMPANY_ADDRESS", "Regd. Office (Bill aur Excel par bhi yahi)"), ("ADDRESS2", "Doosra office"), ("BRANCH", "Branch Office"),
              ("LR_PREFIX", "RGP number ka prefix"), ("LR_START", "Pehla RGP number (is software se banne wala)"),
              ("LR_COPIES", "LR ki copies (comma se alag; har copy ka alag page)"),
              ("BILL_PREFIX", "Bill number ka prefix"), ("BILL_START", "Pehla bill number"), ("BILL_COPIES", "Bill ki copies (comma se alag)"),
              ("APP_URL", "App ka online link (QR scan par LR isi se khulegi)"), ("WA_TO", "WhatsApp number jis par LR PDF jaani hai (WhatsApp API ho to)"),
              ] + [(k, l) for k, l, _ in BANK_FIELDS]
    with st.form("company"):
        vals = {k: st.text_input(lab, value=cfg(k), key="cfg_" + k) for k, lab in FIELDS}
        st.markdown("**📋 Details sharing protocol: Consignment Report mein client ko kya dikhana hai**")
        _now = share_company()
        for _i in range(0, len(SHARE), 3):
            for _c, (_k, _t) in zip(st.columns(3), SHARE[_i:_i + 3]):
                vals["_" + _k] = _c.checkbox(_t, value=_k in _now, key="cfg_sh_" + _k)
        st.caption("Ye un sab clients par lagta hai jinki Parties page par apni setting nahi hai.")
        logo = st.file_uploader("Logo (png/jpg)", type=["png", "jpg", "jpeg"])
        stamp_up = st.file_uploader("Rubber stamp (png/jpg) - bill par lagega", type=["png", "jpg", "jpeg"])
        sign_up = st.file_uploader("Digital signature (png/jpg) - LR aur bill par lagega", type=["png", "jpg", "jpeg"])
        if st.form_submit_button("💾 Save Company Details", use_container_width=True, type="primary"):
            try:
                cfg_save({**{k: v.strip() for k, v in vals.items() if not k.startswith("_")}, "REPORT_SHARE": ",".join(k for k in SHARE_K if vals["_" + k])})
                for up, path, ink, mw in ((logo, LOGO, None, 700), (stamp_up, STAMP, (88, 60, 185), 900), (sign_up, SIGN, (20, 50, 200), 700)):
                    if up is not None:
                        data = up.getvalue()
                        if path == LOGO:   # logo ke rang waise hi rahein
                            from PIL import Image
                            im = Image.open(io.BytesIO(data)).convert("RGBA"); im.thumbnail((mw, mw)); im.save(path, "PNG")
                        else:
                            open(path, "wb").write(prep_png(data, ink=ink, max_w=mw))
                st.success("Save ho gaya. Ab se PDF mein ye details aayengi.")
            except Exception as e:
                st.error(f"Save nahi hua: {e}")
    if _sb():
        st.caption("Online app mein upload kiya logo / stamp / sign app restart hone par hat sakta hai - pakka rakhne ke liye logo.png, stamp.png, signature.png GitHub mein daalein.")
    for path, cap in ((LOGO, "Logo"), (SIGN, "Signature"), (STAMP, "Rubber stamp")):
        if os.path.exists(path):
            st.image(path, width=150, caption=cap)

st.session_state.pop("_defer", None)   # na chala ho to agli baar mat chalao
