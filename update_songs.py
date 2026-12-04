#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
カラオケ選曲ナビ — 毎日のデータ更新（GitHub Actions から実行。手動実行も可）。  v3 2026-12-04

  1) songs.json       : 収録している歌手の新しい曲（今年と去年）を、歌手の番号（artistId）で確かめて足す
  2) hot.json         : Apple Music Japan「トップソング」TOP100。songs.json の曲に結びつける
  3) artist_ids.json  : 歌手の名前 → 歌手の番号。ここに無い歌手の新曲は足さない（同じ名前の別人が混じるため）

守ること（v2 までの失敗から）:
  - 歌手は名前でなく artistId で見る（YUI・RIKKI など、同じ名前の別人の曲が入っていた）
  - 足すのはシングルの表題曲だけ（アルバムの曲・ライブ・録り直し・別バージョン・再発売は足さない）
  - 1人の歌手は1回に2曲まで・今年と去年を合わせて8曲まで
  - 人気のチャート（TOP100）に出ていない曲には「人気」「定番」や場面を付けない（有料の場面別・おすすめを薄めない）
  - DAM/JOYSOUND は確かめられないので null（未確認）
  - id は短い形（英数字 + 8桁）。前の id は変えない
  - hot.json と artist_ids.json も、ここで Git に入れる（前は songs.json しか入っていなかった）
  - TOP100 に出た、まだ無い歌手の曲は1曲ずつ足す（場面は付けない）。その歌手の番号も覚える

usage: python3 update_songs.py [--no-songs] [--no-hot] [--no-git]
"""
import json, re, sys, os, time, hashlib, unicodedata, urllib.request, urllib.error, datetime, collections, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
SONGS, HOT, IDS = (os.path.join(HERE, n) for n in ("songs.json", "hot.json", "artist_ids.json"))
TODAY = datetime.date.today()
MIN_YEAR = TODAY.year - 1
MAX_NEW_TOTAL, PER_RUN, PER_ARTIST = 120, 2, 8
BATCH, LIMIT = 8, 200
UA = "Mozilla/5.0"
RSS = "https://rss.marketingtools.apple.com/api/v2/jp/music/most-played/100/songs.json"

ALT = re.compile(r"feat\.?|ft\.|remix|リミックス|ver\.|version|バージョン|edit|\bmix\b|\bmixed\b|acoustic|アコースティック|tv ?size|tvサイズ|short ver|full ver|instrumental|インスト|inst\.|karaoke|カラオケ|off ?vocal|\blive\b|ライブ|ライヴ|piano|ピアノ|2\d{3} ver|\(from|\[from|- from|movie|映画|radio|オルゴール|cover|カバー|\bbgm\b|作業用|demo|デモ|medley|メドレー|sped up|slowed|concert|コンサート|\btour\b|ツアー|公演|anniversary|premium|tiny desk|en vivo|en direct|orchestra|オーケストラ|弾き語り|first take|一発撮り|- ?jazz ?-|jazz ver|re-?record|self ?cover|セルフカバー|\(20\d\d\)|\[20\d\d\]|20\d\d\.\d\d|\bsolo\b|\bbeat\b|intro\b|outro\b|interlude|\bskit\b|ドラマcd|朗読|ダイジェスト|全曲試聴|トレーラー|reprise|english|japanese|korean|chinese|日本語|英語|韓国語|中国語|remaster|リマスター|mono\b|stereo\b|a cappella|アカペラ|extended|mashup|マッシュアップ|伴奏|采样|anime size|アニメサイズ|game size|ゲームサイズ|《|soundtrack|preventer wind|\(feat", re.I)
BADCOL = re.compile(r"dj mix|\(live|live at|live in|ライブ|ライヴ|\btour\b|ツアー|concert|コンサート|cover|カバー|tribute|トリビュート|remix|リミックス|instrumental|カラオケ|オルゴール|セルフカバー|re-?record|jazz|orchestra|オーケストラ|公演|anniversary|acoustic|remaster|リマスター", re.I)
GENL = {"jpop": "邦楽", "anime": "アニソン", "vocaloid": "ボカロ", "band": "バンド", "western": "洋楽", "kpop": "K-POP", "chinese": "華語", "enka": "演歌・昭和"}
NOT_INHERIT_MOOD = {"定番", "懐メロ"}


def na(a):
    a = a.lower()
    a = re.split(r"feat|／|/| x |×|（|\(|&|,|、|，", a)[0]
    return re.sub(r"\s+", "", a)
def nt(t):
    t = re.sub(r"[（(].*?[)）]", "", t)
    t = re.sub(r"[\[【].*?[\]】]", "", t)
    return re.sub(r"[\s・〜~,.!?’'\-－―！？、。☆♡★♪]", "", t.lower())
# 同じ名前の別人の番号が付いていた歌手（2026-12-04 に1組ずつ見て外した）。ここにある歌手の新曲は足さない
BLOCK = {"domino", "rikki", "k", "19", "rebecca", "iwish", "doriko", "easypop", "minato", "赤い鳥", "森川美穂"}
def clean(t):
    """合成文字・特別な空白・似た字をふつうの字に直す（Hey! Sɑy! JUMP の ɑ など）"""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", t).replace("\u0251", "a").replace("\xa0", " ")).strip()
def solo(a):
    """「DAOKO×米津玄師」「40mP feat. 初音ミク」のような組の名前から、その歌手だけの名前を取る（新曲に相手の名前を付けない）"""
    return re.split(r"\s*(?:\bfeat\b\.?|featuring|／|×|（|\()", a)[0].strip() or a
def key(t, a): return nt(t) + "|" + na(a)
def dtag(y): return "〜60年代前" if y < 1960 else (f"{(y//10)*10}年代" if y >= 2000 else f"{(y//10)*10%100}年代")
def etag(y): return "令和" if y >= 2019 else ("平成" if y >= 1989 else "昭和")
def new_id(t, a):
    s = re.sub(r"[^a-z0-9]+", "-", (t + "-" + a).lower()).strip("-")[:32].strip("-") or "song"
    return s + "-" + hashlib.md5(key(t, a).encode()).hexdigest()[:8]
def year_of(r):
    m = re.match(r"(\d{4})", r.get("releaseDate") or "")
    return int(m.group(1)) if m else 0
def is_title_track(r):
    """シングルの表題曲か"""
    col = r.get("collectionName") or ""
    base = re.sub(r" - (Single|EP)$", "", col)
    if (r.get("trackNumber") == 1 and (r.get("trackCount") or 99) <= 4) and not BADCOL.search(col): return True
    return nt(r.get("trackName") or "") == nt(base) and (r.get("trackCount") or 99) <= 8 and not BADCOL.search(col)

_last = [0.0]
def fetch_json(url, tries=4, gap=3.2):
    err = None
    for k in range(tries):
        w = gap - (time.time() - _last[0])
        if w > 0: time.sleep(w)
        try:
            _last[0] = time.time()
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=45) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            err = e; time.sleep(60 * (k + 1) if e.code in (429, 403) else 3)
        except Exception as e:
            err = e; time.sleep(3)
    print("  fetch失敗:", url[:90], err); return None


class Catalog:
    def __init__(self, songs, ids):
        self.songs, self.ids_map = songs, ids
        self.disp, self.prof = {}, {}
        for s in songs:
            k = na(s["artist"]); self.disp.setdefault(k, s["artist"])
            p = self.prof.setdefault(k, {"genre": collections.Counter(), "voice": collections.Counter(), "moods": collections.Counter(),
                                         "scenes": collections.Counter(), "energy": [], "difficulty": []})
            w = 3 if s.get("dam") is not None else 1
            p["genre"][s.get("genre")] += w; p["voice"][s.get("voice")] += w
            if s.get("dam") is not None or s.get("joysound"):
                p["moods"].update(m for m in (s.get("moods") or []) if m not in NOT_INHERIT_MOOD); p["scenes"].update(s.get("scenes") or [])
                p["energy"].append(s.get("energy") or 3); p["difficulty"].append(s.get("difficulty") or 3)
        self.by_key = {key(s["title"], s["artist"]): s for s in songs}
        self.song_ids = {s["id"] for s in songs}
        self.titles = collections.defaultdict(dict)      # 歌手 → {曲名: 年}
        for s in songs: self.titles[na(s["artist"])][nt(s["title"])] = s.get("year") or 0
        self.names = {na(s["artist"]) for s in songs}
        self.no_new = {k for k, p in self.prof.items() if p["genre"] and p["genre"].most_common(1)[0][0] == "chinese"}   # 華語の新曲は、日本のカラオケにあるか分からないので足さない

    def find(self, title, artist):
        s = self.by_key.get(key(title, artist))
        if s: return s
        base = nt(re.sub(r"\s-\s.*$", "", title))        # 「革命道中 - On The Way」のような副題
        for k2, s2 in self.by_key.items():
            t2, a2 = k2.split("|", 1)
            if a2 == na(artist) and base and (t2 == base or nt(re.sub(r"\s-\s.*$", "", s2["title"])) == base): return s2
        return None

    def add(self, title, artist, year, popular, genre=None, voice=None):
        title, artist = clean(title), clean(artist)
        k = na(artist); p = self.prof.get(k)
        g = genre or (p["genre"].most_common(1)[0][0] if p else None) or "jpop"
        v = voice or (p["voice"].most_common(1)[0][0] if p else None) or "any"
        s = {"id": new_id(title, artist), "title": title, "reading": title, "artist": clean(solo(self.disp.get(k, artist))), "year": year, "genre": g, "voice": v,
             "energy": 3, "difficulty": 3, "scenes": [], "moods": [], "tags": [x for x in (dtag(year), etag(year), GENL.get(g, ""), "最新曲") if x], "dam": None, "joysound": None}
        if s["id"] in self.song_ids: return None
        if popular: self.make_popular(s)
        self.songs.append(s); self.song_ids.add(s["id"]); self.by_key[key(title, artist)] = s
        self.titles[k][nt(title)] = year; self.disp.setdefault(k, artist)
        return s

    def make_popular(self, s):
        """チャートに出た曲：「人気」の札と、その歌手の手作りの曲の場面・気分を付ける"""
        if "人気" not in s["tags"]: s["tags"].append("人気")
        p = self.prof.get(na(s["artist"]))
        if p and p["energy"] and not s["moods"]:
            s["moods"] = [x for x, _ in p["moods"].most_common(2)]
            s["scenes"] = s["scenes"] or [x for x, _ in p["scenes"].most_common(3)]
            s["energy"] = round(sum(p["energy"]) / len(p["energy"])); s["difficulty"] = round(sum(p["difficulty"]) / len(p["difficulty"]))


def pick_new(cat, k, rows):
    """その歌手（k）の曲の一覧から、足してよい曲だけを新しい順に返す"""
    old = {}                                              # 曲名 → いちばん古い年
    for r in rows:
        t = nt(r.get("trackName") or ""); y = year_of(r)
        if t and y: old[t] = min(old.get(t, 9999), y)
    out, seen = [], set()
    if k in BLOCK or k in cat.no_new: return out
    for r in sorted(rows, key=lambda r: r.get("releaseDate") or "", reverse=True):
        t = r.get("trackName") or ""; y = year_of(r); n = nt(t)
        if not n or y < MIN_YEAR or (r.get("releaseDate") or "")[:10] > TODAY.isoformat(): continue
        if ALT.search(t) or n in seen or not is_title_track(r): continue
        if old.get(n, 9999) < MIN_YEAR: continue           # 再発売
        if cat.titles[k].get(n): continue                  # もうある
        if n in cat.names and n != k: continue             # 曲名と歌手の入れ替わり
        m = re.search(r"[(（](.+?)[)）]", t)
        if m and (cat.titles[k].get(nt(m.group(1))) or nt(m.group(1)) in seen): continue   # 「춤 (CHOOM)」と「CHOOM」
        seen.add(n); out.append((clean(t), y))
    return out


def update_songs(cat):
    by_id = collections.defaultdict(list)
    for k, v in cat.ids_map.items(): by_id[v["id"]].append(k)
    ids = sorted(by_id); added = 0; miss = 0
    for i in range(0, len(ids), BATCH):
        if added >= MAX_NEW_TOTAL: break
        b = ids[i:i + BATCH]
        r = fetch_json("https://itunes.apple.com/lookup?id=" + ",".join(map(str, b)) + f"&entity=song&country=JP&limit={LIMIT}&sort=recent")
        if not r: miss += 1; continue
        rows = collections.defaultdict(list)
        for x in r.get("results", []):
            if x.get("wrapperType") == "track": rows[x.get("artistId")].append(x)
        for aid in b:
            for k in by_id[aid]:
                have = sum(1 for y in cat.titles[k].values() if y >= MIN_YEAR)
                room = min(PER_RUN, max(0, PER_ARTIST - have))
                for t, y in pick_new(cat, k, rows[aid])[:room]:
                    if added < MAX_NEW_TOTAL and cat.add(t, cat.disp.get(k, cat.ids_map[k]["name"]), y, False): added += 1
        if i % (BATCH * 20) == 0: print(f"  進捗 {i}/{len(ids)} added={added}", flush=True)
    print(f"songs: added={added} 取れなかった組={miss} total={len(cat.songs)}")
    return added


RSS_GENRE = (("K-Pop", "kpop"), ("アニメ", "anime"), ("演歌", "enka"), ("ボーカロイド", "vocaloid"), ("J-Pop", "jpop"), ("歌謡曲", "enka"))
def update_hot(cat):
    feed = (fetch_json(RSS) or {}).get("feed")
    if not feed or len(feed.get("results", [])) < 50:
        print("hot: 取得失敗（前の hot.json のまま）"); return 0
    items, added, unresolved = [], 0, 0
    for i, r in enumerate(feed["results"], 1):
        title, artist = r.get("name", ""), r.get("artistName", "")
        y = int((r.get("releaseDate") or str(TODAY))[:4])
        s = cat.find(title, artist)
        if not s:
            g = None
            if na(artist) not in cat.prof:
                names = [x.get("name") for x in r.get("genres", [])]
                g = next((v for n, v in RSS_GENRE if n in names), None) or ("jpop" if re.search(r"[ぁ-んァ-ヶ一-龠]", title + artist) else "western")
            s = cat.add(title, artist, y, True, genre=g)
            if s:
                added += 1
                try: cat.ids_map.setdefault(na(artist), {"id": int(r["artistId"]), "name": artist})
                except Exception: pass
        elif s.get("dam") is None and y >= MIN_YEAR: cat.make_popular(s)
        if not s: unresolved += 1
        items.append({"rank": i, "title": title, "artist": artist, "songId": s["id"] if s else None, "releaseDate": r.get("releaseDate"), "url": r.get("url")})
    json.dump({"updatedAt": TODAY.isoformat(), "source": "Apple Music Japan トップソング（最も再生された曲）", "items": items}, open(HOT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"hot: {len(items)}曲 未収録={unresolved} songs追加={added} updated={feed.get('updated')}")
    return added


def commit_side_files():
    """workflow は songs.json だけを入れるので、hot.json と artist_ids.json はここで入れる（GitHub Actions の中だけ）"""
    if os.environ.get("GITHUB_ACTIONS") != "true" or "--no-git" in sys.argv: return
    def g(*a): return subprocess.run(["git", "-C", HERE, *a], capture_output=True, text=True)
    files = [f for f in ("hot.json", "artist_ids.json") if g("status", "--porcelain", "--", f).stdout.strip()]
    if not files: return
    g("config", "user.name", "github-actions[bot]"); g("config", "user.email", "github-actions[bot]@users.noreply.github.com")
    g("add", "--", *files)
    c = g("commit", "-m", f"chore: 人気TOP100の更新 {TODAY.isoformat()}", "--", *files)
    p = g("push")
    print("hot.json commit", c.returncode, "push", p.returncode, (p.stderr or "")[-200:])


def main():
    songs = json.load(open(SONGS, encoding="utf-8")); ids = json.load(open(IDS, encoding="utf-8"))
    n0 = len(songs); cat = Catalog(songs, ids)
    if "--no-hot" not in sys.argv: update_hot(cat)
    if "--no-songs" not in sys.argv: update_songs(cat)
    sid = [s["id"] for s in cat.songs]
    assert len(sid) == len(set(sid)), "id重複"
    assert len(cat.songs) >= n0, "曲数が減った"
    assert max(len(x) for x in sid) < 100, "id が長すぎる"
    json.dump(cat.songs, open(SONGS, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    json.dump(cat.ids_map, open(IDS, "w", encoding="utf-8"), ensure_ascii=False, indent=0, sort_keys=True)
    commit_side_files()
    print(f"added_new={len(cat.songs)-n0} total={len(cat.songs)}")


if __name__ == "__main__":
    main()
