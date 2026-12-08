"""Bảng điểm Thượng Hải Let Go: đọc bài nộp từ Google Form (Sheet xuất CSV) + tự tìm video YouTube theo hashtag,
kiểm tra hashtag, lấy số liệu công khai, tính điểm, ghi data.json.
- YouTube: số liệu + hashtag qua YouTube Data API chính thức (cần YT_API_KEY).
- TikTok: ngày đăng tự đọc từ mã video; hashtag đọc qua TikTok oEmbed nếu TikTok còn trả caption,
  nếu không thì chờ BTC/Claude đánh dấu cột "TikTok đủ hashtag"; số liệu điền vào cột trong Sheet.
- Facebook: hashtag và số liệu do BTC điền vào cột trong Sheet.
Chạy: YT_API_KEY=... python quet.py"""
import csv, io, json, os, re, sys, unicodedata, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta

VN = timezone(timedelta(hours=7))
YT = "https://www.googleapis.com/youtube/v3/"
UA = {"User-Agent": "bang-diem/1.0"}

def lay(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return r.read().decode("utf-8")

def yt(ham, **ts):
    ts["key"] = os.environ["YT_API_KEY"]
    return json.loads(lay(YT + ham + "?" + urllib.parse.urlencode(ts)))

def doc(p, mac_dinh):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError): return mac_dinh

def bo_dau(s):
    s = unicodedata.normalize("NFD", s.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower()

def cot(dong, *ten):
    """Lấy giá trị cột theo tên (không phân biệt hoa thường, dấu)."""
    for k, v in dong.items():
        if any(t in bo_dau(k or "") for t in ten): return (v or "").strip()
    return ""

def so(x):
    x = re.sub(r"[^\d]", "", str(x or ""))
    return int(x) if x else 0

def yt_id(link):
    m = re.search(r"(?:v=|youtu\.be/|shorts/|live/)([\w-]{11})", link or "")
    return m.group(1) if m else None

def tags(chu):
    return set(t.lower() for t in re.findall(r"#\w+", chu or ""))

CO = ("co", "có", "x", "ok", "1", "yes", "true", "đủ", "du")

def tt_luc(link):
    """Giờ đăng TikTok: 32 bit đầu của mã video là thời điểm đăng (Unix)."""
    m = re.search(r"/(?:video|photo)/(\d{15,})", link or "")
    return datetime.fromtimestamp(int(m.group(1)) >> 32, timezone.utc) if m else None

def ngoai_gio(cfg, luc):
    if not luc: return []
    tu, chot = datetime.fromisoformat(cfg["tu_ngay"]), datetime.fromisoformat(cfg["chot"])
    return [] if tu <= luc <= chot else ["(đăng ngoài thời gian thi)"]

def thieu_tag(cfg, chu):
    co = tags(chu)
    return [h for h in cfg["hashtag"] if h.lower() not in co]

def diem(c): return c["share"] * 3 + c["cmt"] * 2 + c["like"] + c["view"] // 100

# ---------- nguồn dữ liệu ----------
def doc_form(cfg, lay=lay):
    if not cfg.get("sheet_csv"): return []
    rows = list(csv.DictReader(io.StringIO(lay(cfg["sheet_csv"]))))
    out = []
    for r in rows:
        dv = cot(r, "don vi", "ten kenh", "ho ten", "ten nguoi")
        if not dv: continue
        out.append(dict(don_vi=dv, noi_dung=cot(r, "ten video", "tieu de", "noi dung"), luc=cot(r, "dau thoi gian", "timestamp"),
            yt=cot(r, "link youtube"), tt=cot(r, "link tiktok"), fb=cot(r, "link facebook"),
            tt_so=[so(cot(r, x + " tiktok")) for x in ("chia se", "binh luan", "like", "xem")],
            fb_so=[so(cot(r, x + " facebook")) for x in ("chia se", "binh luan", "like", "xem")],
            fb_ok=cot(r, "facebook du hashtag").lower() in CO, tt_ok=cot(r, "tiktok du hashtag").lower() in CO,
            loai=cot(r, "loai").strip(), loai_ly_do=cot(r, "ly do loai")))
    return out

def yt_so_lieu(ids, yt=yt):
    out = {}
    ids = list(dict.fromkeys(i for i in ids if i))
    for i in range(0, len(ids), 50):
        for v in yt("videos", part="snippet,statistics", id=",".join(ids[i:i+50]), maxResults=50).get("items", []):
            out[v["id"]] = v
    return out

def yt_tim(cfg, yt=yt):
    if not cfg.get("tu_tim_youtube"): return []
    ids, token = [], None
    tu = datetime.fromisoformat(cfg["tu_ngay"]).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for _ in range(cfg.get("so_trang_tim_kiem", 2)):
        ts = dict(part="id", q=" ".join(cfg["hashtag"]), type="video", order="date", maxResults=50, publishedAfter=tu)
        if token: ts["pageToken"] = token
        kq = yt("search", **ts)
        ids += [x["id"]["videoId"] for x in kq.get("items", [])]
        token = kq.get("nextPageToken")
        if not token: break
    return ids

def tiktok_caption(link, lay=lay):
    try:
        j = json.loads(lay("https://www.tiktok.com/oembed?url=" + urllib.parse.quote(link, safe="")))
        return (j.get("title") or None), j.get("author_name", "")  # TikTok đã bỏ caption khỏi oEmbed (12/2026)
    except Exception:
        return None, ""

# ---------- dựng bảng ----------
def kenh_yt(cfg, v):
    sn, st = v["snippet"], v.get("statistics", {})
    dang = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))
    chu = sn.get("title", "") + " " + sn.get("description", "") + " " + " ".join("#" + t for t in sn.get("tags", []))
    th = thieu_tag(cfg, chu)
    tu, chot = datetime.fromisoformat(cfg["tu_ngay"]), datetime.fromisoformat(cfg["chot"])
    if not (tu <= dang <= chot): th = th + ["(đăng ngoài thời gian thi)"]
    return dict(nen_tang="YouTube", nguoi_dang=sn["channelTitle"], link="https://www.youtube.com/watch?v=" + v["id"],
                luc=dang.astimezone(VN).strftime("%d/%m %H:%M"), share=0, cmt=int(st.get("commentCount", 0)),
                like=int(st.get("likeCount", 0)), view=int(st.get("viewCount", 0)), thieu=th)

def kenh_tay(ten, link, nguoi, s, th):
    return dict(nen_tang=ten, nguoi_dang=nguoi, link=link, luc="", share=s[0], cmt=s[1], like=s[2], view=s[3], thieu=th)

def dung(cfg, form, yt_data, tim_ids, cu, tiktok=tiktok_caption):
    diem_cu = {g["ma"]: g["diem"] for g in cu.get("tvc", [])}
    bai, da_dung = [], set()
    for f in form:
        kenh = []
        i = yt_id(f["yt"])
        if i and i in yt_data:
            kenh.append(kenh_yt(cfg, yt_data[i])); da_dung.add(i)
        elif f["yt"]:
            kenh.append(kenh_tay("YouTube", f["yt"], f["don_vi"], [0, 0, 0, 0], ["(link không đọc được)"]))
        if f["tt"]:
            cap, tac_gia = tiktok(f["tt"])
            th = [] if f["tt_ok"] else (thieu_tag(cfg, cap) if cap else ["(chờ kiểm tra hashtag)"])
            luc = tt_luc(f["tt"])
            c = kenh_tay("TikTok", f["tt"], tac_gia or f["don_vi"], f["tt_so"], th + ngoai_gio(cfg, luc))
            if luc: c["luc"] = luc.astimezone(VN).strftime("%d/%m %H:%M")
            kenh.append(c)
        if f["fb"]:
            kenh.append(kenh_tay("Facebook", f["fb"], f["don_vi"], f["fb_so"], [] if f["fb_ok"] else ["(BTC chưa xác nhận hashtag)"]))
        if not kenh: continue
        ma = "f-" + (f["yt"] or f["tt"] or f["fb"])
        g = dict(ma=ma, don_vi=f["don_vi"], noi_dung=f["noi_dung"] or "", kenh=kenh)
        if f["loai"]: g["_loai"] = f["loai_ly_do"] or "BTC loại"
        bai.append(g)
    for i in tim_ids:  # video YouTube tự tìm được nhưng chưa nộp form
        if i in da_dung or i not in yt_data: continue
        v = yt_data[i]
        bai.append(dict(ma="f-https://www.youtube.com/watch?v=" + i, don_vi=v["snippet"]["channelTitle"], noi_dung=v["snippet"]["title"], kenh=[kenh_yt(cfg, v)]))
        da_dung.add(i)
    for g in bai:
        t = {k: sum(c[k] for c in g["kenh"] if not c["thieu"]) for k in ("share", "cmt", "like", "view")}
        d = diem(t)
        loai = "_loai" in g
        g.update(t, diem=d, hop_le=any(not c["thieu"] for c in g["kenh"]), chinh_thuc=d, loai=loai, phu=False,
                 hau_kiem=dict(da_kiem=loai, rac=0, clone=0, ghi_chu=g.pop("_loai", "")))
        g["tang"] = max(0, d - diem_cu[g["ma"]]) if g["ma"] in diem_cu else 0
        g["co"] = g["ma"] in diem_cu and diem_cu[g["ma"]] > 0 and d >= 3 * diem_cu[g["ma"]] and g["tang"] >= 300
    hop = sorted((g for g in bai if g["hop_le"] and not g["loai"]), key=lambda g: (-g["chinh_thuc"], -g["share"]))
    da_co = set()
    for g in hop:  # mỗi đơn vị xếp hạng bằng 01 video điểm cao nhất
        if bo_dau(g["don_vi"]) in da_co: g["phu"] = True
        da_co.add(bo_dau(g["don_vi"]))
    chinh = [g for g in hop if not g["phu"]]
    for i, g in enumerate(chinh):  # chỉ top N có hạng, còn lại "Không xếp hạng"
        g["khong_hang"] = i >= cfg.get("so_hang", 10)
    tvc = chinh + [g for g in hop if g["phu"]] + [g for g in bai if g["loai"]] + [g for g in bai if not g["hop_le"] and not g["loai"]]
    return dict(cap_nhat=datetime.now(VN).isoformat(timespec="seconds"), chot=cfg["chot"], hashtag=cfg["hashtag"], link_form=cfg.get("link_form", ""), tvc=tvc)

def main():
    cfg = doc("config.json", None)
    if not cfg: sys.exit("Thiếu config.json")
    if not os.environ.get("YT_API_KEY"): sys.exit("Thiếu biến YT_API_KEY")
    form = doc_form(cfg)
    tim = yt_tim(cfg)
    data = yt_so_lieu([yt_id(f["yt"]) for f in form] + tim)
    d = dung(cfg, form, data, tim, doc("data.json", {}))
    with open("data.json", "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False, indent=1)
    print("Form:", len(form), "| tự tìm YouTube:", len(tim), "| ghi", len(d["tvc"]), "bài")

if __name__ == "__main__":
    main()
