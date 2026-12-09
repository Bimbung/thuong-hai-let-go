"""Bảng điểm Thượng Hải Let Go: tự tìm bài có hashtag trên YouTube, TikTok, Facebook, tự xét điều kiện, tính điểm, ghi data.json.
- YouTube: YouTube Data API chính thức (YT_API_KEY), quét mỗi giờ.
- TikTok, Facebook: tìm theo hashtag qua Apify (APIFY_TOKEN), mặc định 6 giờ một lần để tiết kiệm credit.
- Ảnh: AI Claude xem ảnh bìa/khung hình, loại bài không phải cảnh Thượng Hải (ANTHROPIC_API_KEY, không có thì bỏ qua bước này).
- Sheet (Google Form/BTC, tuỳ chọn): gộp link nhiều nền tảng của cùng 1 TVC, đổi tên đơn vị, đánh dấu Loại.
- kho.json: nhớ các bài đã thấy và kết quả AI để không quét/kiểm lại.
Chạy: YT_API_KEY=... APIFY_TOKEN=... ANTHROPIC_API_KEY=... python quet.py"""
import base64, csv, io, json, os, re, sys, unicodedata, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta

VN = timezone(timedelta(hours=7))
YT = "https://www.googleapis.com/youtube/v3/"
UA = {"User-Agent": "Mozilla/5.0 (bang-diem)"}
CO = ("co", "có", "x", "ok", "1", "yes", "true", "đủ", "du")

# ---------- tiện ích ----------
def lay(url, data=None, headers=None, timeout=60, raw=False):
    h = dict(UA, **(headers or {}))
    if data is not None:
        data = json.dumps(data).encode(); h["Content-Type"] = "application/json"
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
        return (r.read(), r.headers.get("Content-Type", "")) if raw else r.read().decode("utf-8")

def doc(p, mac_dinh):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError): return mac_dinh

def ghi(p, d):
    with open(p, "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False, indent=1)

def bo_dau(s):
    s = unicodedata.normalize("NFD", (s or "").replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower()

def ten_chuan(s):  # để so tên tài khoản giữa các nền tảng
    return re.sub(r"[^a-z0-9]", "", bo_dau(s))

def cot(dong, *ten):
    for k, v in dong.items():
        if any(t in bo_dau(k or "") for t in ten): return (v or "").strip()
    return ""

def so(x):
    x = re.sub(r"[^\d]", "", str(x or ""))
    return int(x) if x else 0

def tg(s):
    if not s: return None
    if isinstance(s, (int, float)): return datetime.fromtimestamp(s, timezone.utc)
    try: return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError: return None

def tags(chu):
    return set(t.lower() for t in re.findall(r"#\w+", chu or ""))

def thieu_tag(cfg, chu):
    co = tags(chu)
    return [h for h in cfg["hashtag"] if h.lower() not in co]

def diem(c): return c["share"] * 3 + c["cmt"] * 2 + c["like"] + c["view"] // 100

def gio(cfg, k): return datetime.fromisoformat(cfg[k])

def trong_han(cfg, luc): return gio(cfg, "tu_ngay") <= luc <= gio(cfg, "chot")

# ---------- nhận diện link ----------
def yt_id(link):
    m = re.search(r"(?:v=|youtu\.be/|shorts/|live/)([\w-]{11})", link or "")
    return m.group(1) if m else None

def tt_id(link):
    m = re.search(r"/(?:video|photo)/(\d{15,})", link or "")
    return m.group(1) if m else None

def fb_ids(link):
    return set(re.findall(r"(?:posts/|videos/|reel/|story_fbid=|fbid=|permalink/)(pfbid\w+|\d{6,})", link or ""))

def khoa_link(link):
    """Các khoá để khớp link trong Sheet với bài tìm được."""
    if yt_id(link): return {"YouTube:" + yt_id(link)}
    if tt_id(link): return {"TikTok:" + tt_id(link)}
    return {"Facebook:" + i for i in fb_ids(link)}

def tt_luc(link):  # 32 bit đầu của mã video TikTok là giờ đăng
    i = tt_id(link)
    return datetime.fromtimestamp(int(i) >> 32, timezone.utc) if i else None

def la_anh(link):  # bài ảnh (không phải video) thì không phải TVC
    return bool(re.search(r"/photos?/|/photo\.php|/photo\?|/photo$", link or ""))

def yt_thoi_luong(s):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m: return None
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se

# ---------- nguồn: YouTube ----------
def yt(ham, **ts):
    ts["key"] = os.environ["YT_API_KEY"]
    return json.loads(lay(YT + ham + "?" + urllib.parse.urlencode(ts)))

def yt_tim(cfg, yt=yt):
    ids, token = [], None
    tu = gio(cfg, "tu_ngay").astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for _ in range(cfg.get("so_trang_tim_kiem", 2)):
        ts = dict(part="id", q=" ".join(cfg["hashtag"]), type="video", order="date", maxResults=50, publishedAfter=tu)
        if token: ts["pageToken"] = token
        kq = yt("search", **ts)
        ids += [x["id"]["videoId"] for x in kq.get("items", [])]
        token = kq.get("nextPageToken")
        if not token: break
    return ids

def yt_chi_tiet(ids, yt=yt):
    out = []
    ids = list(dict.fromkeys(i for i in ids if i))
    for i in range(0, len(ids), 50):
        out += yt("videos", part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50])).get("items", [])
    return out

def tu_youtube(v):
    sn, st = v["snippet"], v.get("statistics", {})
    th = sn.get("thumbnails", {})
    anh = [(th.get("maxres") or th.get("standard") or th.get("high") or {}).get("url"), f"https://i.ytimg.com/vi/{v['id']}/hq2.jpg"]
    return dict(khoa="YouTube:" + v["id"], nen_tang="YouTube", link="https://www.youtube.com/watch?v=" + v["id"],
                nguoi_dang=sn.get("channelTitle", ""), tai_khoan=sn.get("channelId", ""), tieu_de=sn.get("title", ""),
                chu=sn.get("title", "") + " " + sn.get("description", "") + " " + " ".join("#" + t for t in sn.get("tags", [])),
                luc=sn.get("publishedAt"), share=0, cmt=int(st.get("commentCount", 0)), like=int(st.get("likeCount", 0)),
                view=int(st.get("viewCount", 0)), thoi_luong=yt_thoi_luong(v.get("contentDetails", {}).get("duration")),
                anh=[a for a in anh if a], chia_se_lai=False, mat=False)

# ---------- nguồn: Apify (TikTok, Facebook) ----------
def apify(actor, dau_vao, token, lay=lay):
    url = f"https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items?timeout=280"
    return json.loads(lay(url, data=dau_vao, headers={"Authorization": "Bearer " + token}, timeout=320))

def tu_tiktok(it):
    if it.get("error") or not it.get("webVideoUrl") or it.get("isAd"): return None
    au, vm = it.get("authorMeta") or {}, it.get("videoMeta") or {}
    chu = (it.get("text") or "") + " " + " ".join("#" + (h.get("name") or "") for h in it.get("hashtags") or [] if isinstance(h, dict))
    return dict(khoa="TikTok:" + str(it.get("id") or tt_id(it["webVideoUrl"])), nen_tang="TikTok", link=it["webVideoUrl"],
                nguoi_dang=au.get("nickName") or au.get("name") or "", tai_khoan=au.get("name") or "",
                tieu_de=(it.get("text") or "")[:120], chu=chu, luc=it.get("createTimeISO") or it.get("createTime"),
                share=so(it.get("shareCount")), cmt=so(it.get("commentCount")), like=so(it.get("diggCount")),
                view=so(it.get("playCount")), thoi_luong=vm.get("duration"),
                anh=[a for a in (vm.get("coverUrl"), vm.get("originalCoverUrl")) if a][:1], chia_se_lai=False)

def tim_anh(o, out=None):
    out = [] if out is None else out
    if isinstance(o, dict):
        for k, v in o.items():
            if isinstance(v, str) and v.startswith("http") and (k in ("uri", "thumbnail", "image", "src") or "scontent" in v): out.append(v)
            else: tim_anh(v, out)
    elif isinstance(o, list):
        for v in o: tim_anh(v, out)
    return out

def tu_facebook(it):
    if it.get("error") or not it.get("url"): return None
    u = it.get("user") or {}
    pid = it.get("postId") or it.get("id") or (sorted(fb_ids(it["url"])) or [it["url"]])[0]
    return dict(khoa="Facebook:" + str(pid), khoa_phu=["Facebook:" + i for i in fb_ids(it["url"])], nen_tang="Facebook", link=it["url"],
                nguoi_dang=u.get("name") or it.get("pageName") or "", tai_khoan=u.get("id") or u.get("profileUrl") or "",
                tieu_de=(it.get("text") or "")[:120], chu=it.get("text") or "", luc=it.get("date") or it.get("time"),
                share=so(it.get("sharesCount") or it.get("shares")), cmt=so(it.get("commentsCount") or it.get("comments")),
                like=so(it.get("likesCount") or it.get("likes") or it.get("reactionsCount")), view=so(it.get("viewsCount") or it.get("videoViewCount")),
                thoi_luong=None, anh=list(dict.fromkeys(tim_anh(it.get("attachments") or it.get("media") or [])))[:2],
                chia_se_lai=bool(it.get("sharedPost") or it.get("sharedPostUrl") or it.get("isShared")))

# ---------- nguồn: Sheet (tuỳ chọn, cho BTC) ----------
def doc_sheet(cfg, lay=lay):
    if not cfg.get("sheet_csv"): return []
    out = []
    for r in csv.DictReader(io.StringIO(lay(cfg["sheet_csv"]))):
        dv = cot(r, "don vi", "ten kenh", "ho ten", "ten nguoi")
        yt_, tt_, fb_ = cot(r, "link youtube"), cot(r, "link tiktok"), cot(r, "link facebook")
        if not dv or not (yt_ or tt_ or fb_): continue
        out.append(dict(don_vi=dv, noi_dung=cot(r, "ten video", "tieu de", "noi dung"), yt=yt_, tt=tt_, fb=fb_,
            tt_so=[so(cot(r, x + " tiktok")) for x in ("chia se", "binh luan", "like", "xem")],
            fb_so=[so(cot(r, x + " facebook")) for x in ("chia se", "binh luan", "like", "xem")],
            fb_ok=cot(r, "facebook du hashtag").lower() in CO, tt_ok=cot(r, "tiktok du hashtag").lower() in CO,
            loai=cot(r, "loai").strip(), loai_ly_do=cot(r, "ly do loai")))
    return out

# ---------- AI kiểm cảnh Thượng Hải ----------
AI_HOI = ("Đây là ảnh bìa/khung hình của một video dự thi cuộc thi video du lịch Thượng Hải (Trung Quốc). "
          "Quy định: hình phải quay ở Thượng Hải, không dùng cảnh trên mạng. Hãy xét DỄ DÃI: trả ok=true nếu ảnh cho thấy "
          "hoặc có thể là cảnh Thượng Hải (phố xá, Bến Thượng Hải, Lục Gia Chủy, tháp Minh Châu, Dự Viên, phố Nam Kinh, "
          "Chu Gia Giác, khách sạn, nhà hàng, người đi du lịch ở Thượng Hải...), hoặc ảnh chỉ là chữ/tiêu đề nên không đủ "
          "để kết luận. Chỉ trả ok=false khi ảnh rõ ràng KHÔNG phải cảnh Thượng Hải: nơi khác rõ ràng (Việt Nam, nước khác), "
          "hình trò chơi điện tử, quay màn hình, nội dung không liên quan đến du lịch. ly_do: một câu tiếng Việt ngắn.")
AI_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}, "ly_do": {"type": "string"}},
             "required": ["ok", "ly_do"], "additionalProperties": False}

def tai_anh(url, lay=lay):
    try:
        b, ct = lay(url, timeout=30, raw=True)
    except Exception:
        return None
    ct = ct.split(";")[0].strip().lower()
    if ct not in ("image/jpeg", "image/png", "image/webp", "image/gif") or len(b) < 1000 or len(b) > 4_500_000: return None
    return {"type": "image", "source": {"type": "base64", "media_type": ct, "data": base64.standard_b64encode(b).decode()}}

def ai_kiem(cfg, bai, tai_anh=tai_anh):
    """Trả {"ok": bool, "ly_do": str}, hoặc None nếu chưa kiểm được (không tải được ảnh, AI từ chối...)."""
    anh = [a for a in (tai_anh(u) for u in bai.get("anh", [])[:2]) if a]
    if not anh: return None
    import anthropic
    client = anthropic.Anthropic()
    tin = [{"role": "user", "content": anh + [{"type": "text", "text": AI_HOI + "\nCaption: " + (bai.get("tieu_de") or "")[:300]}]}]
    cau_hinh = dict(model=cfg.get("ai_model", "claude-opus-5-5"), max_tokens=2000, messages=tin,
                    output_config={"effort": "low", "format": {"type": "json_schema", "schema": AI_SCHEMA}})
    try:
        r = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **cau_hinh)
    except anthropic.BadRequestError:
        r = client.messages.create(**cau_hinh)  # tài khoản chưa có fallback thì gọi thường
    if r.stop_reason in ("refusal", "max_tokens"): return None
    txt = next((b.text for b in r.content if b.type == "text"), "")
    try:
        kq = json.loads(txt)
        return {"ok": bool(kq["ok"]), "ly_do": str(kq.get("ly_do", ""))[:200]}
    except (ValueError, KeyError):
        return None

# ---------- xét điều kiện từng bài ----------
def ly_do_loai(cfg, b, ai, quet_cuoi):
    th = list(thieu_tag(cfg, b.get("chu")))
    luc = tg(b.get("luc")) or (tt_luc(b["link"]) if b["nen_tang"] == "TikTok" else None)
    if luc and not trong_han(cfg, luc): th.append("(đăng ngoài thời gian thi)")
    if b.get("chia_se_lai"): th.append("(chia sẻ lại bài người khác)")
    if cfg.get("chi_tinh_video") and la_anh(b.get("link")): th.append("(bài ảnh, không phải video TVC)")
    if b.get("mat"): th.append("(không còn công khai)")
    elif quet_cuoi and b.get("thay_cuoi") and tg(quet_cuoi) - tg(b["thay_cuoi"]) > timedelta(hours=cfg.get("mat_sau_gio", 26)):
        th.append("(không còn công khai hoặc đã bỏ hashtag)")
    if ai and ai.get("ok") is False: th.append("(AI: không phải cảnh Thượng Hải – " + ai.get("ly_do", "") + ")")
    return th, luc

def kenh_ra(nt, nguoi, link, luc, s, th):
    return dict(nen_tang=nt, nguoi_dang=nguoi, link=link, luc=luc.astimezone(VN).strftime("%d/%m %H:%M") if luc else "",
                share=s[0], cmt=s[1], like=s[2], view=s[3], thieu=th)

# ---------- dựng bảng ----------
def dung(cfg, kho, sheet, bay_gio, diem_cu=None):
    bai, ai_kq, quet = kho.get("bai", {}), kho.get("ai", {}), kho.get("quet_cuoi", {})
    diem_cu = diem_cu or {}
    chi_muc = {}
    for k, b in bai.items():
        for kk in [k] + b.get("khoa_phu", []): chi_muc[kk] = k
    nhom, da_dung = [], set()
    # 1) Sheet: mỗi dòng là 01 TVC; BTC dùng để gộp link nhiều nền tảng, đặt tên đơn vị, đánh dấu Loại
    for s in sheet:
        g = dict(don_vi=s["don_vi"], noi_dung=s["noi_dung"], bai=[], tay=[], loai=s["loai"], loai_ly_do=s["loai_ly_do"], so_tay={})
        for nt, link in (("YouTube", s["yt"]), ("TikTok", s["tt"]), ("Facebook", s["fb"])):
            if not link: continue
            k = next((chi_muc[x] for x in khoa_link(link) if x in chi_muc), None)
            if k:
                if k not in da_dung: g["bai"].append(k); da_dung.add(k)
                g["so_tay"][k] = s["tt_so"] if nt == "TikTok" else s["fb_so"] if nt == "Facebook" else [0, 0, 0, 0]
            elif nt == "TikTok": g["tay"].append((nt, link, s["tt_so"], s["tt_ok"]))
            elif nt == "Facebook": g["tay"].append((nt, link, s["fb_so"], s["fb_ok"]))
            else: g["tay"].append((nt, link, [0, 0, 0, 0], False))
        nhom.append(g)
    # 2) bài tự tìm theo hashtag: gộp vào TVC cùng tên tài khoản và cùng thời lượng (lệch <= 1 giây), mỗi nền tảng 01 bài
    for k in sorted(bai, key=lambda k: str(bai[k].get("luc") or "")):
        if k in da_dung: continue
        b, gan = bai[k], None
        if thieu_tag(cfg, b.get("chu")) and not b.get("tung_hop_le"): continue  # kết quả tìm kiếm na ná, không phải bài dự thi
        for g in nhom:
            if any(bai[x]["nen_tang"] == b["nen_tang"] for x in g["bai"]) or any(t[0] == b["nen_tang"] for t in g["tay"]): continue
            ten = ten_chuan(b.get("nguoi_dang"))
            cung_ten = ten != "" and any(n == ten for n in [ten_chuan(g["don_vi"])] + [ten_chuan(bai[x].get("nguoi_dang")) for x in g["bai"]])
            tl = [bai[x]["thoi_luong"] for x in g["bai"] if bai[x].get("thoi_luong") is not None]
            khop_tl = b.get("thoi_luong") is None or not tl or any(abs(t - b["thoi_luong"]) <= 1 for t in tl)
            if cung_ten and khop_tl: gan = g; break
        if gan: gan["bai"].append(k)
        else: nhom.append(dict(don_vi=b.get("nguoi_dang") or b.get("tai_khoan") or b["nen_tang"], noi_dung=b.get("tieu_de", ""),
                               bai=[k], tay=[], loai="", loai_ly_do="", so_tay={}))
        da_dung.add(k)
    # 3) tính điểm từng TVC
    tvc = []
    for g in nhom:
        kenh, ghi_chu = [], []
        for k in g["bai"]:
            b = bai[k]
            th, luc = ly_do_loai(cfg, b, ai_kq.get(k), quet.get(b["nen_tang"]))
            tay = g["so_tay"].get(k) or [0, 0, 0, 0]  # số Chrome/BTC ghi vào Sheet mỗi giờ: lấy số lớn hơn
            kenh.append(kenh_ra(b["nen_tang"], b.get("nguoi_dang", ""), b["link"], luc,
                                [max(a, t) for a, t in zip([b["share"], b["cmt"], b["like"], b["view"]], tay)], th))
            if k not in ai_kq: ghi_chu.append(b["nen_tang"] + ": AI chưa kiểm ảnh")
        for nt, link, s, ok in g["tay"]:  # link BTC điền tay, chưa tìm được qua hashtag
            th = [] if ok else ["(chưa xác nhận hashtag)"]
            luc = tt_luc(link) if nt == "TikTok" else None
            if luc and not trong_han(cfg, luc): th.append("(đăng ngoài thời gian thi)")
            if cfg.get("chi_tinh_video") and la_anh(link): th.append("(bài ảnh, không phải video TVC)")
            kenh.append(kenh_ra(nt, g["don_vi"], link, luc, s, th))
        if not kenh: continue
        ma = "f-" + kenh[0]["link"]
        t = {x: sum(c[x] for c in kenh if not c["thieu"]) for x in ("share", "cmt", "like", "view")}
        d, loai = diem(t), bool(g["loai"])
        tvc.append(dict(ma=ma, don_vi=g["don_vi"], noi_dung=(g["noi_dung"] or "")[:120], kenh=kenh, **t, diem=d,
                        hop_le=any(not c["thieu"] for c in kenh), chinh_thuc=d, loai=loai, phu=False, khong_hang=False,
                        hau_kiem=dict(da_kiem=loai, rac=0, clone=0, ghi_chu=(g["loai_ly_do"] or "BTC loại") if loai else "; ".join(ghi_chu)),
                        tang=max(0, d - diem_cu[ma]) if ma in diem_cu else 0,
                        co=ma in diem_cu and diem_cu[ma] > 0 and d >= 3 * diem_cu[ma] and d - diem_cu[ma] >= 300))
    hop = sorted((g for g in tvc if g["hop_le"] and not g["loai"]), key=lambda g: (-g["chinh_thuc"], -g["share"]))
    da_co = set()
    for g in hop:  # mỗi đơn vị xếp hạng bằng 01 TVC điểm cao nhất
        if ten_chuan(g["don_vi"]) in da_co: g["phu"] = True
        da_co.add(ten_chuan(g["don_vi"]))
    chinh = [g for g in hop if not g["phu"]]
    for i, g in enumerate(chinh): g["khong_hang"] = i >= cfg.get("so_hang", 10)
    ds = chinh + [g for g in hop if g["phu"]] + [g for g in tvc if g["loai"]] + [g for g in tvc if not g["hop_le"] and not g["loai"]]
    return dict(cap_nhat=bay_gio.isoformat(timespec="seconds"), chot=cfg["chot"], hashtag=cfg["hashtag"], tvc=ds)

# ---------- chạy ----------
def den_luc(kho, nt, moi_gio, bay_gio):
    cuoi = tg(kho["lan_goi"].get(nt))
    return not cuoi or bay_gio - cuoi >= timedelta(hours=moi_gio, minutes=-10)

def cap_nhat(kho, ds, bay_gio, cfg, luu_het=False):
    for b in ds:
        cu = kho["bai"].get(b["khoa"])
        if cu is None and thieu_tag(cfg, b.get("chu")) and not luu_het: continue  # bài lạ không có hashtag: không lưu
        cu = cu or {}
        b["tung_hop_le"] = cu.get("tung_hop_le") or not thieu_tag(cfg, b.get("chu"))
        b["thay_dau"] = cu.get("thay_dau") or bay_gio.isoformat(timespec="seconds")
        b["thay_cuoi"] = bay_gio.isoformat(timespec="seconds")
        kho["bai"][b["khoa"]] = b

def quet_youtube(cfg, kho, bay_gio, them=()):
    cu = [k.split(":", 1)[1] for k, b in kho["bai"].items() if b["nen_tang"] == "YouTube"]
    them = {i for i in them if i and i not in cu}  # link YouTube thí sinh/BTC gửi qua Sheet
    ct = yt_chi_tiet(yt_tim(cfg) + cu + sorted(them))
    thay = {v["id"] for v in ct}
    for i in cu:
        if i not in thay: kho["bai"]["YouTube:" + i]["mat"] = True  # bị xoá hoặc chuyển riêng tư
    cap_nhat(kho, [tu_youtube(v) for v in ct if v["id"] not in them], bay_gio, cfg)
    cap_nhat(kho, [tu_youtube(v) for v in ct if v["id"] in them], bay_gio, cfg, luu_het=True)
    kho["quet_cuoi"]["YouTube"] = bay_gio.isoformat(timespec="seconds")
    return len(ct)

def quet_apify(cfg, kho, bay_gio, token, apify=apify, ep=False, tt_links=()):
    ap, tag, kq = cfg.get("apify", {}), cfg["hashtag"][0].lstrip("#"), {}
    viec = (("TikTok", ap.get("tiktok_actor"), {"hashtags": [tag], "resultsPerPage": ap.get("so_bai", 50), "shouldDownloadCovers": False,
             "shouldDownloadVideos": False, "shouldDownloadSlideshowImages": False, "shouldDownloadSubtitles": False}, tu_tiktok),
            ("Facebook", ap.get("facebook_actor"), {"keywordList": [tag], "resultsLimit": ap.get("so_bai", 50)}, tu_facebook))
    den = {nt: bool(token and actor and (ep or den_luc(kho, nt, ap.get("moi_gio", 6), bay_gio))) for nt, actor, _, _ in viec}
    for nt, actor, dau_vao, doi in viec:
        if not den[nt]: continue
        kho["lan_goi"][nt] = bay_gio.isoformat(timespec="seconds")
        try:
            tho = apify(actor, dau_vao, token)
            loi = [str(it.get("error") or it.get("errorDescription")) for it in tho
                   if isinstance(it, dict) and (it.get("error") or it.get("errorDescription"))]
            ds = [b for b in (doi(it) for it in tho) if b]
            ds = [b for b in ds if not thieu_tag(cfg, b["chu"])]  # trang hashtag có cả bài na ná, chỉ giữ bài đúng hashtag
            cap_nhat(kho, ds, bay_gio, cfg)
            if len(tho) < ap.get("so_bai", 50) or len(ds) < len(tho):  # đã thấy hết bài đúng hashtag thì mới xét bài biến mất
                kho["quet_cuoi"][nt] = bay_gio.isoformat(timespec="seconds")
            kq[nt] = f"{len(ds)} bài đúng hashtag (Apify trả {len(tho)} mục)" + (f", báo: {loi[0][:150]}" if loi else "")
        except Exception as e:
            kq[nt] = "lỗi: " + str(e)[:200]
    # TikTok theo link: trang hashtag của TikTok hay chưa hiện bài mới, nên mở thẳng từng bài đã biết link
    # (link thí sinh/BTC gửi qua Sheet, và bài đã lưu mà lượt này trang hashtag không hiện)
    # Mỗi lượt chỉ mở link MỚI (chưa lưu, chưa thử trong thu_lai_gio giờ); mỗi lam_moi_link_gio giờ mở lại tất cả để cập nhật số liệu.
    luc = bay_gio.isoformat(timespec="seconds")
    da_thay = {k for k, b in kho["bai"].items() if b.get("thay_cuoi") == luc}
    thu = kho.setdefault("thu_link", {})
    theo_id = {}
    for l in [l.split("?")[0] for l in tt_links] + [b["link"] for b in kho["bai"].values() if b["nen_tang"] == "TikTok"]:
        i = tt_id(l)
        if i and i not in theo_id and "TikTok:" + i not in da_thay: theo_id[i] = l
    lam_moi = ep or den_luc(kho, "TikTok link", ap.get("lam_moi_link_gio", 12), bay_gio)
    cho = timedelta(hours=ap.get("thu_lai_gio", 6), minutes=-10)
    links = [l for i, l in theo_id.items() if lam_moi or ("TikTok:" + i not in kho["bai"] and (not tg(thu.get(i)) or bay_gio - tg(thu.get(i)) >= cho))]
    links = links[:ap.get("so_link_toi_da", 30)]
    if token and links and ap.get("tiktok_link_actor"):
        for l in links: thu[tt_id(l)] = luc
        if lam_moi: kho["lan_goi"]["TikTok link"] = luc
        try:
            tho = apify(ap["tiktok_link_actor"], {"postURLs": links, "shouldDownloadCovers": False, "shouldDownloadVideos": False,
                                                   "shouldDownloadSlideshowImages": False, "shouldDownloadSubtitles": False}, token)
            ds = [b for b in (tu_tiktok(it) for it in tho) if b]
            cap_nhat(kho, ds, bay_gio, cfg, luu_het=True)
            kq["TikTok theo link"] = f"{len(ds)}/{len(links)} bài"
        except Exception as e:
            kq["TikTok theo link"] = "lỗi: " + str(e)[:200]
    return kq

def main():
    cfg = doc("config.json", None)
    if not cfg: sys.exit("Thiếu config.json")
    kho = doc("kho.json", {})
    for k in ("bai", "ai", "quet_cuoi", "lan_goi"): kho.setdefault(k, {})
    bay_gio = datetime.now(VN)
    try: sheet = doc_sheet(cfg)
    except Exception as e: sheet = []; print("Sheet lỗi:", e)
    if os.environ.get("YT_API_KEY"):
        try: print("YouTube:", quet_youtube(cfg, kho, bay_gio, them=[yt_id(s["yt"]) for s in sheet]), "video")
        except Exception as e:
            chi_tiet = e.read().decode("utf-8", "replace")[:300] if hasattr(e, "read") else ""
            print("YouTube lỗi:", e, chi_tiet)
    ep = os.environ.get("APIFY_NGAY") == "true"  # bấm Run workflow và tick "apify_ngay": quét Apify ngay, không chờ đến hạn
    print("Apify:", quet_apify(cfg, kho, bay_gio, os.environ.get("APIFY_TOKEN"), ep=ep, tt_links=[s["tt"] for s in sheet]))
    if os.environ.get("ANTHROPIC_API_KEY") and cfg.get("ai_kiem_anh", True):
        dem = 0  # mỗi bài kiểm 01 lần, tối đa ai_toi_da bài mỗi lượt
        for k, b in kho["bai"].items():
            if k in kho["ai"] or dem >= cfg.get("ai_toi_da", 20) or thieu_tag(cfg, b.get("chu")): continue
            dem += 1
            try:
                kq = ai_kiem(cfg, b)
                if kq: kho["ai"][k] = dict(kq, luc=bay_gio.isoformat(timespec="seconds"))
            except Exception as e:
                print("AI lỗi", k, e)
        print("AI đã kiểm:", dem, "bài")
    diem_cu = {g["ma"]: g["diem"] for g in doc("data.json", {}).get("tvc", [])}
    d = dung(cfg, kho, sheet, bay_gio, diem_cu)
    ghi("kho.json", kho); ghi("data.json", d)
    print("Sheet:", len(sheet), "dòng | ghi", len(d["tvc"]), "TVC")

if __name__ == "__main__":
    main()
"""Bảng điểm Thượng Hải Let Go: tự tìm bài có hashtag trên YouTube, TikTok, Facebook, tự xét điều kiện, tính điểm, ghi data.json.
- YouTube: YouTube Data API chính thức (YT_API_KEY), quét mỗi giờ.
- TikTok, Facebook: tìm theo hashtag qua Apify (APIFY_TOKEN), mặc định 6 giờ một lần để tiết kiệm credit.
- Ảnh: AI Claude xem ảnh bìa/khung hình, loại bài không phải cảnh Thượng Hải (ANTHROPIC_API_KEY, không có thì bỏ qua bước này).
- Sheet (Google Form/BTC, tuỳ chọn): gộp link nhiều nền tảng của cùng 1 TVC, đổi tên đơn vị, đánh dấu Loại.
- kho.json: nhớ các bài đã thấy và kết quả AI để không quét/kiểm lại.
Chạy: YT_API_KEY=... APIFY_TOKEN=... ANTHROPIC_API_KEY=... python quet.py"""
import base64, csv, io, json, os, re, sys, unicodedata, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta

VN = timezone(timedelta(hours=7))
YT = "https://www.googleapis.com/youtube/v3/"
UA = {"User-Agent": "Mozilla/5.0 (bang-diem)"}
CO = ("co", "có", "x", "ok", "1", "yes", "true", "đủ", "du")

# ---------- tiện ích ----------
def lay(url, data=None, headers=None, timeout=60, raw=False):
    h = dict(UA, **(headers or {}))
    if data is not None:
        data = json.dumps(data).encode(); h["Content-Type"] = "application/json"
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
        return (r.read(), r.headers.get("Content-Type", "")) if raw else r.read().decode("utf-8")

def doc(p, mac_dinh):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError): return mac_dinh

def ghi(p, d):
    with open(p, "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False, indent=1)

def bo_dau(s):
    s = unicodedata.normalize("NFD", (s or "").replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower()

def ten_chuan(s):  # để so tên tài khoản giữa các nền tảng
    return re.sub(r"[^a-z0-9]", "", bo_dau(s))

def cot(dong, *ten):
    for k, v in dong.items():
        if any(t in bo_dau(k or "") for t in ten): return (v or "").strip()
    return ""

def so(x):
    x = re.sub(r"[^\d]", "", str(x or ""))
    return int(x) if x else 0

def tg(s):
    if not s: return None
    if isinstance(s, (int, float)): return datetime.fromtimestamp(s, timezone.utc)
    try: return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError: return None

def tags(chu):
    return set(t.lower() for t in re.findall(r"#\w+", chu or ""))

def thieu_tag(cfg, chu):
    co = tags(chu)
    return [h for h in cfg["hashtag"] if h.lower() not in co]

def diem(c): return c["share"] * 3 + c["cmt"] * 2 + c["like"] + c["view"] // 100

def gio(cfg, k): return datetime.fromisoformat(cfg[k])

def trong_han(cfg, luc): return gio(cfg, "tu_ngay") <= luc <= gio(cfg, "chot")

# ---------- nhận diện link ----------
def yt_id(link):
    m = re.search(r"(?:v=|youtu\.be/|shorts/|live/)([\w-]{11})", link or "")
    return m.group(1) if m else None

def tt_id(link):
    m = re.search(r"/(?:video|photo)/(\d{15,})", link or "")
    return m.group(1) if m else None

def fb_ids(link):
    return set(re.findall(r"(?:posts/|videos/|reel/|story_fbid=|fbid=|permalink/)(pfbid\w+|\d{6,})", link or ""))

def khoa_link(link):
    """Các khoá để khớp link trong Sheet với bài tìm được."""
    if yt_id(link): return {"YouTube:" + yt_id(link)}
    if tt_id(link): return {"TikTok:" + tt_id(link)}
    return {"Facebook:" + i for i in fb_ids(link)}

def tt_luc(link):  # 32 bit đầu của mã video TikTok là giờ đăng
    i = tt_id(link)
    return datetime.fromtimestamp(int(i) >> 32, timezone.utc) if i else None

def la_anh(link):  # bài ảnh (không phải video) thì không phải TVC
    return bool(re.search(r"/photos?/|/photo\.php|/photo\?|/photo$", link or ""))

def yt_thoi_luong(s):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m: return None
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se

# ---------- nguồn: YouTube ----------
def yt(ham, **ts):
    ts["key"] = os.environ["YT_API_KEY"]
    return json.loads(lay(YT + ham + "?" + urllib.parse.urlencode(ts)))

def yt_tim(cfg, yt=yt):
    ids, token = [], None
    tu = gio(cfg, "tu_ngay").astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for _ in range(cfg.get("so_trang_tim_kiem", 2)):
        ts = dict(part="id", q=" ".join(cfg["hashtag"]), type="video", order="date", maxResults=50, publishedAfter=tu)
        if token: ts["pageToken"] = token
        kq = yt("search", **ts)
        ids += [x["id"]["videoId"] for x in kq.get("items", [])]
        token = kq.get("nextPageToken")
        if not token: break
    return ids

def yt_chi_tiet(ids, yt=yt):
    out = []
    ids = list(dict.fromkeys(i for i in ids if i))
    for i in range(0, len(ids), 50):
        out += yt("videos", part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50])).get("items", [])
    return out

def tu_youtube(v):
    sn, st = v["snippet"], v.get("statistics", {})
    th = sn.get("thumbnails", {})
    anh = [(th.get("maxres") or th.get("standard") or th.get("high") or {}).get("url"), f"https://i.ytimg.com/vi/{v['id']}/hq2.jpg"]
    return dict(khoa="YouTube:" + v["id"], nen_tang="YouTube", link="https://www.youtube.com/watch?v=" + v["id"],
                nguoi_dang=sn.get("channelTitle", ""), tai_khoan=sn.get("channelId", ""), tieu_de=sn.get("title", ""),
                chu=sn.get("title", "") + " " + sn.get("description", "") + " " + " ".join("#" + t for t in sn.get("tags", [])),
                luc=sn.get("publishedAt"), share=0, cmt=int(st.get("commentCount", 0)), like=int(st.get("likeCount", 0)),
                view=int(st.get("viewCount", 0)), thoi_luong=yt_thoi_luong(v.get("contentDetails", {}).get("duration")),
                anh=[a for a in anh if a], chia_se_lai=False, mat=False)

# ---------- nguồn: Apify (TikTok, Facebook) ----------
def apify(actor, dau_vao, token, lay=lay):
    url = f"https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items?timeout=280"
    return json.loads(lay(url, data=dau_vao, headers={"Authorization": "Bearer " + token}, timeout=320))

def tu_tiktok(it):
    if it.get("error") or not it.get("webVideoUrl") or it.get("isAd"): return None
    au, vm = it.get("authorMeta") or {}, it.get("videoMeta") or {}
    chu = (it.get("text") or "") + " " + " ".join("#" + (h.get("name") or "") for h in it.get("hashtags") or [] if isinstance(h, dict))
    return dict(khoa="TikTok:" + str(it.get("id") or tt_id(it["webVideoUrl"])), nen_tang="TikTok", link=it["webVideoUrl"],
                nguoi_dang=au.get("nickName") or au.get("name") or "", tai_khoan=au.get("name") or "",
                tieu_de=(it.get("text") or "")[:120], chu=chu, luc=it.get("createTimeISO") or it.get("createTime"),
                share=so(it.get("shareCount")), cmt=so(it.get("commentCount")), like=so(it.get("diggCount")),
                view=so(it.get("playCount")), thoi_luong=vm.get("duration"),
                anh=[a for a in (vm.get("coverUrl"), vm.get("originalCoverUrl")) if a][:1], chia_se_lai=False)

def tim_anh(o, out=None):
    out = [] if out is None else out
    if isinstance(o, dict):
        for k, v in o.items():
            if isinstance(v, str) and v.startswith("http") and (k in ("uri", "thumbnail", "image", "src") or "scontent" in v): out.append(v)
            else: tim_anh(v, out)
    elif isinstance(o, list):
        for v in o: tim_anh(v, out)
    return out

def tu_facebook(it):
    if it.get("error") or not it.get("url"): return None
    u = it.get("user") or {}
    pid = it.get("postId") or it.get("id") or (sorted(fb_ids(it["url"])) or [it["url"]])[0]
    return dict(khoa="Facebook:" + str(pid), khoa_phu=["Facebook:" + i for i in fb_ids(it["url"])], nen_tang="Facebook", link=it["url"],
                nguoi_dang=u.get("name") or it.get("pageName") or "", tai_khoan=u.get("id") or u.get("profileUrl") or "",
                tieu_de=(it.get("text") or "")[:120], chu=it.get("text") or "", luc=it.get("date") or it.get("time"),
                share=so(it.get("sharesCount") or it.get("shares")), cmt=so(it.get("commentsCount") or it.get("comments")),
                like=so(it.get("likesCount") or it.get("likes") or it.get("reactionsCount")), view=so(it.get("viewsCount") or it.get("videoViewCount")),
                thoi_luong=None, anh=list(dict.fromkeys(tim_anh(it.get("attachments") or it.get("media") or [])))[:2],
                chia_se_lai=bool(it.get("sharedPost") or it.get("sharedPostUrl") or it.get("isShared")))

# ---------- nguồn: Sheet (tuỳ chọn, cho BTC) ----------
def doc_sheet(cfg, lay=lay):
    if not cfg.get("sheet_csv"): return []
    out = []
    for r in csv.DictReader(io.StringIO(lay(cfg["sheet_csv"]))):
        dv = cot(r, "don vi", "ten kenh", "ho ten", "ten nguoi")
        yt_, tt_, fb_ = cot(r, "link youtube"), cot(r, "link tiktok"), cot(r, "link facebook")
        if not dv or not (yt_ or tt_ or fb_): continue
        out.append(dict(don_vi=dv, noi_dung=cot(r, "ten video", "tieu de", "noi dung"), yt=yt_, tt=tt_, fb=fb_,
            tt_so=[so(cot(r, x + " tiktok")) for x in ("chia se", "binh luan", "like", "xem")],
            fb_so=[so(cot(r, x + " facebook")) for x in ("chia se", "binh luan", "like", "xem")],
            fb_ok=cot(r, "facebook du hashtag").lower() in CO, tt_ok=cot(r, "tiktok du hashtag").lower() in CO,
            loai=cot(r, "loai").strip(), loai_ly_do=cot(r, "ly do loai")))
    return out

# ---------- AI kiểm cảnh Thượng Hải ----------
AI_HOI = ("Đây là ảnh bìa/khung hình của một video dự thi cuộc thi video du lịch Thượng Hải (Trung Quốc). "
          "Quy định: hình phải quay ở Thượng Hải, không dùng cảnh trên mạng. Hãy xét DỄ DÃI: trả ok=true nếu ảnh cho thấy "
          "hoặc có thể là cảnh Thượng Hải (phố xá, Bến Thượng Hải, Lục Gia Chủy, tháp Minh Châu, Dự Viên, phố Nam Kinh, "
          "Chu Gia Giác, khách sạn, nhà hàng, người đi du lịch ở Thượng Hải...), hoặc ảnh chỉ là chữ/tiêu đề nên không đủ "
          "để kết luận. Chỉ trả ok=false khi ảnh rõ ràng KHÔNG phải cảnh Thượng Hải: nơi khác rõ ràng (Việt Nam, nước khác), "
          "hình trò chơi điện tử, quay màn hình, nội dung không liên quan đến du lịch. ly_do: một câu tiếng Việt ngắn.")
AI_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}, "ly_do": {"type": "string"}},
             "required": ["ok", "ly_do"], "additionalProperties": False}

def tai_anh(url, lay=lay):
    try:
        b, ct = lay(url, timeout=30, raw=True)
    except Exception:
        return None
    ct = ct.split(";")[0].strip().lower()
    if ct not in ("image/jpeg", "image/png", "image/webp", "image/gif") or len(b) < 1000 or len(b) > 4_500_000: return None
    return {"type": "image", "source": {"type": "base64", "media_type": ct, "data": base64.standard_b64encode(b).decode()}}

def ai_kiem(cfg, bai, tai_anh=tai_anh):
    """Trả {"ok": bool, "ly_do": str}, hoặc None nếu chưa kiểm được (không tải được ảnh, AI từ chối...)."""
    anh = [a for a in (tai_anh(u) for u in bai.get("anh", [])[:2]) if a]
    if not anh: return None
    import anthropic
    client = anthropic.Anthropic()
    tin = [{"role": "user", "content": anh + [{"type": "text", "text": AI_HOI + "\nCaption: " + (bai.get("tieu_de") or "")[:300]}]}]
    cau_hinh = dict(model=cfg.get("ai_model", "claude-opus-5-5"), max_tokens=2000, messages=tin,
                    output_config={"effort": "low", "format": {"type": "json_schema", "schema": AI_SCHEMA}})
    try:
        r = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **cau_hinh)
    except anthropic.BadRequestError:
        r = client.messages.create(**cau_hinh)  # tài khoản chưa có fallback thì gọi thường
    if r.stop_reason in ("refusal", "max_tokens"): return None
    txt = next((b.text for b in r.content if b.type == "text"), "")
    try:
        kq = json.loads(txt)
        return {"ok": bool(kq["ok"]), "ly_do": str(kq.get("ly_do", ""))[:200]}
    except (ValueError, KeyError):
        return None

# ---------- xét điều kiện từng bài ----------
def ly_do_loai(cfg, b, ai, quet_cuoi):
    th = list(thieu_tag(cfg, b.get("chu")))
    luc = tg(b.get("luc")) or (tt_luc(b["link"]) if b["nen_tang"] == "TikTok" else None)
    if luc and not trong_han(cfg, luc): th.append("(đăng ngoài thời gian thi)")
    if b.get("chia_se_lai"): th.append("(chia sẻ lại bài người khác)")
    if cfg.get("chi_tinh_video") and la_anh(b.get("link")): th.append("(bài ảnh, không phải video TVC)")
    if b.get("mat"): th.append("(không còn công khai)")
    elif quet_cuoi and b.get("thay_cuoi") and tg(quet_cuoi) - tg(b["thay_cuoi"]) > timedelta(hours=cfg.get("mat_sau_gio", 26)):
        th.append("(không còn công khai hoặc đã bỏ hashtag)")
    if ai and ai.get("ok") is False: th.append("(AI: không phải cảnh Thượng Hải – " + ai.get("ly_do", "") + ")")
    return th, luc

def kenh_ra(nt, nguoi, link, luc, s, th):
    return dict(nen_tang=nt, nguoi_dang=nguoi, link=link, luc=luc.astimezone(VN).strftime("%d/%m %H:%M") if luc else "",
                share=s[0], cmt=s[1], like=s[2], view=s[3], thieu=th)

# ---------- dựng bảng ----------
def dung(cfg, kho, sheet, bay_gio, diem_cu=None):
    bai, ai_kq, quet = kho.get("bai", {}), kho.get("ai", {}), kho.get("quet_cuoi", {})
    diem_cu = diem_cu or {}
    chi_muc = {}
    for k, b in bai.items():
        for kk in [k] + b.get("khoa_phu", []): chi_muc[kk] = k
    nhom, da_dung = [], set()
    # 1) Sheet: mỗi dòng là 01 TVC; BTC dùng để gộp link nhiều nền tảng, đặt tên đơn vị, đánh dấu Loại
    for s in sheet:
        g = dict(don_vi=s["don_vi"], noi_dung=s["noi_dung"], bai=[], tay=[], loai=s["loai"], loai_ly_do=s["loai_ly_do"])
        for nt, link in (("YouTube", s["yt"]), ("TikTok", s["tt"]), ("Facebook", s["fb"])):
            if not link: continue
            k = next((chi_muc[x] for x in khoa_link(link) if x in chi_muc), None)
            if k:
                if k not in da_dung: g["bai"].append(k); da_dung.add(k)
            elif nt == "TikTok": g["tay"].append((nt, link, s["tt_so"], s["tt_ok"]))
            elif nt == "Facebook": g["tay"].append((nt, link, s["fb_so"], s["fb_ok"]))
            else: g["tay"].append((nt, link, [0, 0, 0, 0], False))
        nhom.append(g)
    # 2) bài tự tìm theo hashtag: gộp vào TVC cùng tên tài khoản và cùng thời lượng (lệch <= 1 giây), mỗi nền tảng 01 bài
    for k in sorted(bai, key=lambda k: str(bai[k].get("luc") or "")):
        if k in da_dung: continue
        b, gan = bai[k], None
        if thieu_tag(cfg, b.get("chu")) and not b.get("tung_hop_le"): continue  # kết quả tìm kiếm na ná, không phải bài dự thi
        for g in nhom:
            if any(bai[x]["nen_tang"] == b["nen_tang"] for x in g["bai"]) or any(t[0] == b["nen_tang"] for t in g["tay"]): continue
            ten = ten_chuan(b.get("nguoi_dang"))
            cung_ten = ten != "" and any(n == ten for n in [ten_chuan(g["don_vi"])] + [ten_chuan(bai[x].get("nguoi_dang")) for x in g["bai"]])
            tl = [bai[x]["thoi_luong"] for x in g["bai"] if bai[x].get("thoi_luong") is not None]
            khop_tl = b.get("thoi_luong") is None or not tl or any(abs(t - b["thoi_luong"]) <= 1 for t in tl)
            if cung_ten and khop_tl: gan = g; break
        if gan: gan["bai"].append(k)
        else: nhom.append(dict(don_vi=b.get("nguoi_dang") or b.get("tai_khoan") or b["nen_tang"], noi_dung=b.get("tieu_de", ""),
                               bai=[k], tay=[], loai="", loai_ly_do=""))
        da_dung.add(k)
    # 3) tính điểm từng TVC
    tvc = []
    for g in nhom:
        kenh, ghi_chu = [], []
        for k in g["bai"]:
            b = bai[k]
            th, luc = ly_do_loai(cfg, b, ai_kq.get(k), quet.get(b["nen_tang"]))
            kenh.append(kenh_ra(b["nen_tang"], b.get("nguoi_dang", ""), b["link"], luc, [b["share"], b["cmt"], b["like"], b["view"]], th))
            if k not in ai_kq: ghi_chu.append(b["nen_tang"] + ": AI chưa kiểm ảnh")
        for nt, link, s, ok in g["tay"]:  # link BTC điền tay, chưa tìm được qua hashtag
            th = [] if ok else ["(chưa xác nhận hashtag)"]
            luc = tt_luc(link) if nt == "TikTok" else None
            if luc and not trong_han(cfg, luc): th.append("(đăng ngoài thời gian thi)")
            if cfg.get("chi_tinh_video") and la_anh(link): th.append("(bài ảnh, không phải video TVC)")
            kenh.append(kenh_ra(nt, g["don_vi"], link, luc, s, th))
        if not kenh: continue
        ma = "f-" + kenh[0]["link"]
        t = {x: sum(c[x] for c in kenh if not c["thieu"]) for x in ("share", "cmt", "like", "view")}
        d, loai = diem(t), bool(g["loai"])
        tvc.append(dict(ma=ma, don_vi=g["don_vi"], noi_dung=(g["noi_dung"] or "")[:120], kenh=kenh, **t, diem=d,
                        hop_le=any(not c["thieu"] for c in kenh), chinh_thuc=d, loai=loai, phu=False, khong_hang=False,
                        hau_kiem=dict(da_kiem=loai, rac=0, clone=0, ghi_chu=(g["loai_ly_do"] or "BTC loại") if loai else "; ".join(ghi_chu)),
                        tang=max(0, d - diem_cu[ma]) if ma in diem_cu else 0,
                        co=ma in diem_cu and diem_cu[ma] > 0 and d >= 3 * diem_cu[ma] and d - diem_cu[ma] >= 300))
    hop = sorted((g for g in tvc if g["hop_le"] and not g["loai"]), key=lambda g: (-g["chinh_thuc"], -g["share"]))
    da_co = set()
    for g in hop:  # mỗi đơn vị xếp hạng bằng 01 TVC điểm cao nhất
        if ten_chuan(g["don_vi"]) in da_co: g["phu"] = True
        da_co.add(ten_chuan(g["don_vi"]))
    chinh = [g for g in hop if not g["phu"]]
    for i, g in enumerate(chinh): g["khong_hang"] = i >= cfg.get("so_hang", 10)
    ds = chinh + [g for g in hop if g["phu"]] + [g for g in tvc if g["loai"]] + [g for g in tvc if not g["hop_le"] and not g["loai"]]
    return dict(cap_nhat=bay_gio.isoformat(timespec="seconds"), chot=cfg["chot"], hashtag=cfg["hashtag"], tvc=ds)

# ---------- chạy ----------
def den_luc(kho, nt, moi_gio, bay_gio):
    cuoi = tg(kho["lan_goi"].get(nt))
    return not cuoi or bay_gio - cuoi >= timedelta(hours=moi_gio, minutes=-10)

def cap_nhat(kho, ds, bay_gio, cfg, luu_het=False):
    for b in ds:
        cu = kho["bai"].get(b["khoa"])
        if cu is None and thieu_tag(cfg, b.get("chu")) and not luu_het: continue  # bài lạ không có hashtag: không lưu
        cu = cu or {}
        b["tung_hop_le"] = cu.get("tung_hop_le") or not thieu_tag(cfg, b.get("chu"))
        b["thay_dau"] = cu.get("thay_dau") or bay_gio.isoformat(timespec="seconds")
        b["thay_cuoi"] = bay_gio.isoformat(timespec="seconds")
        kho["bai"][b["khoa"]] = b

def quet_youtube(cfg, kho, bay_gio, them=()):
    cu = [k.split(":", 1)[1] for k, b in kho["bai"].items() if b["nen_tang"] == "YouTube"]
    them = {i for i in them if i and i not in cu}  # link YouTube thí sinh/BTC gửi qua Sheet
    ct = yt_chi_tiet(yt_tim(cfg) + cu + sorted(them))
    thay = {v["id"] for v in ct}
    for i in cu:
        if i not in thay: kho["bai"]["YouTube:" + i]["mat"] = True  # bị xoá hoặc chuyển riêng tư
    cap_nhat(kho, [tu_youtube(v) for v in ct if v["id"] not in them], bay_gio, cfg)
    cap_nhat(kho, [tu_youtube(v) for v in ct if v["id"] in them], bay_gio, cfg, luu_het=True)
    kho["quet_cuoi"]["YouTube"] = bay_gio.isoformat(timespec="seconds")
    return len(ct)

def quet_apify(cfg, kho, bay_gio, token, apify=apify, ep=False, tt_links=()):
    ap, tag, kq = cfg.get("apify", {}), cfg["hashtag"][0].lstrip("#"), {}
    viec = (("TikTok", ap.get("tiktok_actor"), {"hashtags": [tag], "resultsPerPage": ap.get("so_bai", 50), "shouldDownloadCovers": False,
             "shouldDownloadVideos": False, "shouldDownloadSlideshowImages": False, "shouldDownloadSubtitles": False}, tu_tiktok),
            ("Facebook", ap.get("facebook_actor"), {"keywordList": [tag], "resultsLimit": ap.get("so_bai", 50)}, tu_facebook))
    den = {nt: bool(token and actor and (ep or den_luc(kho, nt, ap.get("moi_gio", 6), bay_gio))) for nt, actor, _, _ in viec}
    for nt, actor, dau_vao, doi in viec:
        if not den[nt]: continue
        kho["lan_goi"][nt] = bay_gio.isoformat(timespec="seconds")
        try:
            tho = apify(actor, dau_vao, token)
            loi = [str(it.get("error") or it.get("errorDescription")) for it in tho
                   if isinstance(it, dict) and (it.get("error") or it.get("errorDescription"))]
            ds = [b for b in (doi(it) for it in tho) if b]
            ds = [b for b in ds if not thieu_tag(cfg, b["chu"])]  # trang hashtag có cả bài na ná, chỉ giữ bài đúng hashtag
            cap_nhat(kho, ds, bay_gio, cfg)
            if len(tho) < ap.get("so_bai", 50) or len(ds) < len(tho):  # đã thấy hết bài đúng hashtag thì mới xét bài biến mất
                kho["quet_cuoi"][nt] = bay_gio.isoformat(timespec="seconds")
            kq[nt] = f"{len(ds)} bài đúng hashtag (Apify trả {len(tho)} mục)" + (f", báo: {loi[0][:150]}" if loi else "")
        except Exception as e:
            kq[nt] = "lỗi: " + str(e)[:200]
    # TikTok theo link: trang hashtag của TikTok hay chưa hiện bài mới, nên mở thẳng từng bài đã biết link
    # (link thí sinh/BTC gửi qua Sheet, và bài đã lưu mà lượt này trang hashtag không hiện)
    # Mỗi lượt chỉ mở link MỚI (chưa lưu, chưa thử trong moi_gio giờ); đến hạn quét TikTok thì mở lại tất cả để cập nhật số liệu.
    luc = bay_gio.isoformat(timespec="seconds")
    da_thay = {k for k, b in kho["bai"].items() if b.get("thay_cuoi") == luc}
    thu = kho.setdefault("thu_link", {})
    links = [l.split("?")[0] for l in tt_links] + [b["link"] for b in kho["bai"].values() if b["nen_tang"] == "TikTok"]
    links = [l for l in dict.fromkeys(l for l in links if tt_id(l)) if "TikTok:" + tt_id(l) not in da_thay]
    links = [l for l in links if den.get("TikTok") or ("TikTok:" + tt_id(l) not in kho["bai"]
             and (not tg(thu.get(tt_id(l))) or bay_gio - tg(thu.get(tt_id(l))) >= timedelta(hours=ap.get("moi_gio", 6), minutes=-10)))]
    links = links[:ap.get("so_link_toi_da", 30)]
    if token and links and ap.get("tiktok_link_actor"):
        for l in links: thu[tt_id(l)] = luc
        try:
            tho = apify(ap["tiktok_link_actor"], {"postURLs": links, "shouldDownloadCovers": False, "shouldDownloadVideos": False,
                                                   "shouldDownloadSlideshowImages": False, "shouldDownloadSubtitles": False}, token)
            ds = [b for b in (tu_tiktok(it) for it in tho) if b]
            cap_nhat(kho, ds, bay_gio, cfg, luu_het=True)
            kq["TikTok theo link"] = f"{len(ds)}/{len(links)} bài"
        except Exception as e:
            kq["TikTok theo link"] = "lỗi: " + str(e)[:200]
    return kq

def main():
    cfg = doc("config.json", None)
    if not cfg: sys.exit("Thiếu config.json")
    kho = doc("kho.json", {})
    for k in ("bai", "ai", "quet_cuoi", "lan_goi"): kho.setdefault(k, {})
    bay_gio = datetime.now(VN)
    try: sheet = doc_sheet(cfg)
    except Exception as e: sheet = []; print("Sheet lỗi:", e)
    if os.environ.get("YT_API_KEY"):
        try: print("YouTube:", quet_youtube(cfg, kho, bay_gio, them=[yt_id(s["yt"]) for s in sheet]), "video")
        except Exception as e:
            chi_tiet = e.read().decode("utf-8", "replace")[:300] if hasattr(e, "read") else ""
            print("YouTube lỗi:", e, chi_tiet)
    ep = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"  # bấm chạy tay: quét Apify ngay, không chờ 6 giờ
    print("Apify:", quet_apify(cfg, kho, bay_gio, os.environ.get("APIFY_TOKEN"), ep=ep, tt_links=[s["tt"] for s in sheet]))
    if os.environ.get("ANTHROPIC_API_KEY") and cfg.get("ai_kiem_anh", True):
        dem = 0  # mỗi bài kiểm 01 lần, tối đa ai_toi_da bài mỗi lượt
        for k, b in kho["bai"].items():
            if k in kho["ai"] or dem >= cfg.get("ai_toi_da", 20) or thieu_tag(cfg, b.get("chu")): continue
            dem += 1
            try:
                kq = ai_kiem(cfg, b)
                if kq: kho["ai"][k] = dict(kq, luc=bay_gio.isoformat(timespec="seconds"))
            except Exception as e:
                print("AI lỗi", k, e)
        print("AI đã kiểm:", dem, "bài")
    diem_cu = {g["ma"]: g["diem"] for g in doc("data.json", {}).get("tvc", [])}
    d = dung(cfg, kho, sheet, bay_gio, diem_cu)
    ghi("kho.json", kho); ghi("data.json", d)
    print("Sheet:", len(sheet), "dòng | ghi", len(d["tvc"]), "TVC")

if __name__ == "__main__":
    main()
