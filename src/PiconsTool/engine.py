# -*- coding: utf-8 -*-
# Picons Tool - moteur : trouve les chaînes sans picon et les complète.
# Source des logos : projet picons/picons (GPL-3.0), https://github.com/picons/picons
# Ce fichier n'importe rien d'Enigma2 : il se teste aussi sur PC.
from __future__ import print_function

import io
import json
import os
import re
import ssl
import tarfile
import time
import unicodedata

try:
    from urllib.request import Request, urlopen
except ImportError:  # Python 2
    from urllib2 import Request, urlopen

E2 = "/etc/enigma2"
STATE = "/etc/enigma2/picons-tool.json"
CACHE = "/tmp/picons-tool"
LOG = "/tmp/picons-tool.log"
UA = "PiconsTool/1.0 (Enigma2)"
REPO = "picons/picons"
RAW = "https://raw.githubusercontent.com/%s/master/build-source/" % REPO
API = "https://api.github.com/repos/%s/releases/latest" % REPO
PICON_DIRS = ("/usr/share/enigma2/picon", "/picon", "/media/hdd/picon", "/media/usb/picon",
              "/media/mmc/picon", "/media/cf/picon", "/usr/share/enigma2/XPicons/picon")
STYLES = {
    "clair": "light.on.transparent",
    "sombre": "dark.on.transparent",
    "reflet": "dark.on.reflection",
}
IPTV_TYPES = ("4097", "5001", "5002", "5003", "8193", "8739")
SUFFIX = re.compile(r"(uhd|fhd|hd|sd|4k|hevc|h265|raw|backup|tv)$")


def log(msg):
    try:
        with open(LOG, "a") as f:
            f.write(time.strftime("%H:%M:%S ") + msg + "\n")
    except (IOError, OSError):
        pass


# ---------------------------------------------------------------- noms
def snp(name):
    """Nom de picon « SNP » comme Enigma2 : minuscules, a-z 0-9 seulement."""
    if not name:
        return ""
    if not isinstance(name, type(u"")):
        name = name.decode("utf-8", "ignore")
    n = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    n = n.replace("&", "and").replace("+", "plus").replace("*", "star")
    return re.sub("[^a-z0-9]", "", n)


def name_keys(name):
    """Variantes du nom à chercher dans l'index (sans HD, FHD, 4K…)."""
    k = snp(name)
    out = [k] if k else []
    cur = k
    for _ in range(3):
        nxt = SUFFIX.sub("", cur)
        if not nxt or nxt == cur:
            break
        out.append(nxt)
        cur = nxt
    return out



# 1.0.3 : comparaison simplifiée des noms (aucune ressemblance approximative : trop d'erreurs)
NOISE = set("hd fhd uhd sd 4k 8k hevc h265 h264 tv channel ch live backup raw the 1080 1080p 720 720p "
            "50fps 60fps vip hq lq fps multi audio direct en eng".split())
PREFIX = re.compile(r"^\s*([A-Za-z]{2,4})\s*[:|\-]\s+")   # « AR: », « FR | », « UK - »
FEED = re.compile(r"(\bsid\b|0x[0-9a-f]+|^\d{4,5}[hv]\b|\bfeed\b|\btest\b)", re.I)


def loose_key(name):
    """Nom réduit à l'essentiel : « AR: Rotana Kids HD » -> « rotanakids ». Vide pour les flux techniques."""
    if not name:
        return ""
    if not isinstance(name, type(u"")):
        name = name.decode("utf-8", "ignore")
    if FEED.search(name):
        return ""
    n = PREFIX.sub("", name)
    n = unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode("ascii").lower()
    n = n.replace("&", " and ").replace("+", " plus ")
    toks = [t for t in re.split("[^a-z0-9]+", n) if t]
    core = [t for t in toks if t not in NOISE]
    k = "".join(core or toks)
    return k if len(k) >= 2 else ""


def loose_index(snp_idx):
    """Index picons/picons avec aussi les clés sans HD/TV final."""
    out = {}
    for k, v in snp_idx.items():
        out.setdefault(k, v)
        lk = re.sub(r"(uhd|fhd|hd|sd|4k|hevc|tv)$", "", k)
        if lk:
            out.setdefault(lk, v)
    return out


def ref_fields(ref):
    p = ref.split(":")
    # Enigma2 écrit les références en hexadécimal majuscule (eServiceReference.toString)
    return [x.upper() for x in p[:10]] if len(p) >= 10 else None


def file_name(ref):
    """Nom de fichier que getPiconName() d'Enigma2 cherche en premier."""
    f = ref_fields(ref)
    return "_".join(f) if f else None


def lookup_names(ref):
    """Noms que getPiconName() d'OpenATV essaie, dans le même ordre."""
    f = ref_fields(ref)
    if not f:
        return []
    out = ["_".join(f)]
    if not f[6].endswith("0000"):
        f[6] = f[6][:-4] + "0000"
        out.append("_".join(f))
    if f[0] != "1":
        f[0] = "1"
        out.append("_".join(f))
    if f[2] != "1":
        f[2] = "1"
        out.append("_".join(f))
    return out


def name_lookups(name):
    """Noms de fichier par nom de chaîne, comme getPiconName() d'OpenATV."""
    if not name or "SID 0x" in name:
        return []
    utf8 = re.sub(r'[<>:"/\|?*\x00-\x1f]', "_", name).lower()
    legacy = re.sub("[^a-z0-9]", "", utf8.replace("&", "and").replace("+", "plus").replace("*", "star"))
    strip = lambda t: re.sub(r"(fhd|uhd|hd|sd|4k)$", "", t).strip()
    return [x for x in (utf8, legacy, strip(utf8), strip(legacy)) if x and x != "__"]


def index_key(ref):
    """Clé de l'index picons/picons : SID_TSID_ONID_NS en hexa majuscule."""
    f = ref_fields(ref)
    if not f:
        return None
    try:
        return "%X_%X_%X_%X" % tuple(int(x, 16) for x in f[3:7])
    except ValueError:
        return None


# ---------------------------------------------------------------- chaînes
def lamedb_names(e2=E2):
    """{(sid, ns, tsid, onid): nom} depuis lamedb (v4) ou lamedb5."""
    names = {}
    p4 = os.path.join(e2, "lamedb")
    p5 = os.path.join(e2, "lamedb5")
    try:
        if os.path.exists(p4):
            with io.open(p4, encoding="utf-8", errors="ignore") as f:
                lines = f.read().splitlines()
            i = lines.index("services") + 1 if "services" in lines else len(lines)
            while i + 1 < len(lines) and lines[i] != "end":
                p = lines[i].split(":")
                if len(p) >= 4:
                    try:
                        names[tuple(int(x, 16) for x in p[:4])] = lines[i + 1]
                    except ValueError:
                        pass
                i += 3
        elif os.path.exists(p5):
            rx = re.compile(r'^s:([0-9a-f]+):([0-9a-f]+):([0-9a-f]+):([0-9a-f]+):[^,]*,"(.*?)"', re.I)
            with io.open(p5, encoding="utf-8", errors="ignore") as f:
                for line in f:
                    m = rx.match(line)
                    if m:
                        names[tuple(int(m.group(k), 16) for k in range(1, 5))] = m.group(5)
    except (IOError, OSError) as e:
        log("lamedb: %s" % e)
    return names


def bouquet_files(e2=E2):
    out = []
    for kind in ("tv", "radio"):
        top = os.path.join(e2, "bouquets." + kind)
        if not os.path.exists(top):
            continue
        with io.open(top, encoding="utf-8", errors="ignore") as f:
            for line in f:
                m = re.search(r'FROM BOUQUET "([^"]+)"', line)
                if m and os.path.exists(os.path.join(e2, m.group(1))):
                    out.append(os.path.join(e2, m.group(1)))
    # sous-bouquets et bouquets non listés
    for fn in sorted(os.listdir(e2)):
        if fn.startswith("userbouquet.") and fn.endswith((".tv", ".radio")):
            p = os.path.join(e2, fn)
            if p not in out:
                out.append(p)
    return out


def channels(e2=E2):
    """Liste des chaînes uniques : dicts {ref, name, iptv, bouquet}."""
    names = lamedb_names(e2)
    seen = set()
    out = []
    for path in bouquet_files(e2):
        try:
            with io.open(path, encoding="utf-8", errors="ignore") as f:
                lines = f.read().splitlines()
        except (IOError, OSError):
            continue
        bq = ""
        for i, line in enumerate(lines):
            if line.startswith("#NAME "):
                bq = line[6:].strip()
            if not line.startswith("#SERVICE "):
                continue
            ref = line[9:].strip()
            f = ref_fields(ref)
            if not f or f[1] in ("64", "832", "320", "7") or ref.startswith("1:7:"):
                continue  # séparateurs, marqueurs, sous-bouquets
            key = ":".join(x.upper() for x in f)
            if key in seen:
                continue
            seen.add(key)
            desc = ""
            if i + 1 < len(lines) and lines[i + 1].startswith("#DESCRIPTION"):
                desc = lines[i + 1][13:].strip()
            iptv = f[0] in IPTV_TYPES or "%3a//" in ref.lower() or "://" in ref
            name = desc
            if not name:
                try:
                    name = names.get((int(f[3], 16), int(f[6], 16), int(f[4], 16), int(f[5], 16)), "")
                except ValueError:
                    name = ""
            if not name and len(ref.split(":")) > 11:
                name = ref.split(":")[-1]
            name = re.sub(u"[\u0080-\u009f]", u"", name).strip()
            out.append({"ref": ":".join(f), "name": name, "iptv": iptv, "bouquet": bq})
    return out


# ---------------------------------------------------------------- picons présents
def picon_dirs(extra=None):
    out = []
    for d in ([extra] if extra else []) + list(PICON_DIRS):
        if d and os.path.isdir(d):
            r = os.path.realpath(d)
            if r not in [os.path.realpath(x) for x in out]:
                out.append(d.rstrip("/"))
    return out


def best_dir():
    """Dossier qui contient le plus de vrais picons (pas des liens cassés)."""
    best, n_best = None, -1
    for d in picon_dirs():
        try:
            names = [f for f in os.listdir(d) if f.endswith(".png")]
        except OSError:
            continue
        n = sum(1 for f in names[:200] if os.path.isfile(os.path.join(d, f)))
        n = n * len(names) // max(1, min(200, len(names)))
        if n > n_best:
            best, n_best = d, n
    return best


def existing(dirs):
    have = set()
    for d in dirs:
        try:
            for fn in os.listdir(d):
                if fn.endswith(".png"):
                    have.add(fn[:-4])
        except OSError:
            pass
    return have


def has_picon(ch, have):
    for n in lookup_names(ch["ref"]):
        if n in have:
            return True
    return any(n in have for n in name_lookups(ch["name"]))


def target_size(folder):
    """Taille des picons déjà présents dans le dossier (par défaut 400x240)."""
    try:
        from PIL import Image
        for fn in sorted(os.listdir(folder))[:50]:
            if fn.endswith(".png"):
                try:
                    return Image.open(os.path.join(folder, fn)).size
                except Exception:
                    continue
    except (ImportError, OSError):
        pass
    return (400, 240)


def text_files():
    return set(load_state().get("text", []))


def analyse(e2=E2, folder=None, replace_text=False):
    dirs = picon_dirs(folder)
    have = existing(dirs)
    if replace_text:  # les picons texte comptent comme manquants pour chercher un vrai logo
        have -= set(os.path.basename(p)[:-4] for p in text_files())
    chans = channels(e2)
    missing = [c for c in chans if not has_picon(c, have)]
    return {
        "dirs": dirs,
        "total": len(chans),
        "sat": sum(1 for c in chans if not c["iptv"]),
        "iptv": sum(1 for c in chans if c["iptv"]),
        "missing": missing,
        "miss_sat": sum(1 for c in missing if not c["iptv"]),
        "miss_iptv": sum(1 for c in missing if c["iptv"]),
    }


# ---------------------------------------------------------------- réseau
def _ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def http_open(url, timeout=30):
    req = Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    try:
        return urlopen(req, timeout=timeout, context=_ctx())
    except TypeError:
        return urlopen(req, timeout=timeout)


def http_get(url, timeout=30):
    r = http_open(url, timeout)
    try:
        return r.read()
    finally:
        r.close()


def cached(name, url, max_age=6 * 3600):
    """Télécharge un petit fichier en le gardant 6 h dans /tmp."""
    if not os.path.isdir(CACHE):
        os.makedirs(CACHE)
    path = os.path.join(CACHE, name)
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < max_age:
        with open(path, "rb") as f:
            return f.read()
    data = http_get(url)
    with open(path + ".tmp", "wb") as f:
        f.write(data)
    os.rename(path + ".tmp", path)
    return data


def load_index(name):
    out = {}
    for line in cached(name, RAW + name).decode("utf-8", "ignore").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


# 1.0.4 : 3e source, dépôt tv-logo/tv-logos (logos par pays, par nom de chaîne). Règles strictes :
# nom de chaîne en lettres latines, mêmes mots que le fichier (seuls HD/4K/TV/Channel ignorés),
# un seul fichier possible (sinon on ne devine pas le pays), clé d'au moins 6 caractères.
TVLOGOS_TREE = "https://api.github.com/repos/tv-logo/tv-logos/git/trees/main?recursive=1"
TVLOGOS_RAW = "https://raw.githubusercontent.com/tv-logo/tv-logos/main/"
TV_NOISE = set("hd fhd uhd sd 4k tv channel".split())


def strict_key(name):
    if not name:
        return ""
    if not isinstance(name, type(u"")):
        name = name.decode("utf-8", "ignore")
    if FEED.search(name) or re.search(u"[^\x00-ɏ]", name):  # cyrillique, arabe… : le nom latin du fichier ne prouve rien
        return ""
    n = unicodedata.normalize("NFKD", PREFIX.sub("", name)).encode("ascii", "ignore").decode("ascii").lower()
    n = n.replace("&", " and ").replace("+", " plus ")
    k = "".join(t for t in re.split("[^a-z0-9]+", n) if t and t not in TV_NOISE)
    return k if len(k) >= 6 else ""


def tvlogos_index():
    """clé -> chemin, seulement les clés qui ne désignent qu'un seul fichier."""
    tree = json.loads(cached("tvlogos-tree.json", TVLOGOS_TREE, 24 * 3600).decode("utf-8"))
    seen = {}
    for e in tree.get("tree", []):
        p = e.get("path", "")
        if not p.startswith("countries/") or not p.endswith(".png") or "/hd/" in p:
            continue
        base = re.sub(r"-[a-z]{2,3}$", "", p.rsplit("/", 1)[-1][:-4])
        k = strict_key(base.replace("-", " "))
        if k:
            seen.setdefault(k, set()).add(p)
    return dict((k, list(v)[0]) for k, v in seen.items() if len(v) == 1)


IORG_CHANNELS = "https://iptv-org.github.io/api/channels.json"
IORG_LOGOS = "https://iptv-org.github.io/api/logos.json"
NON_LATIN = re.compile(u"[Ѐ-ӿ؀-ۿ]")


def iorg_key(name):
    """Clé de nom pour la base iptv-org : garde le cyrillique et l'arabe (ce sont de vrais noms de chaîne)."""
    if not name:
        return ""
    if not isinstance(name, type(u"")):
        name = name.decode("utf-8", "ignore")
    if FEED.search(name):
        return ""
    n = PREFIX.sub("", name)
    if not NON_LATIN.search(n):
        n = unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode("ascii")
    n = n.lower().replace("&", " and ").replace("+", " plus ")
    k = "".join(t for t in re.split(u"[^0-9a-zЀ-ӿ؀-ۿ]+", n) if t and t not in TV_NOISE)
    return k if len(k) >= (3 if NON_LATIN.search(k) else 4) else ""  # « ANI », « ZOR » : trop court pour être sûr


def iorg_index():
    """1.0.5 : base ouverte iptv-org. clé -> (url, format), seulement les noms qui ne désignent qu'une chaîne."""
    logos = {}
    for lg in json.loads(cached("iorg-logos.json", IORG_LOGOS, 24 * 3600).decode("utf-8")):
        if lg.get("feed") or not lg.get("url"):
            continue
        fmt = (lg.get("format") or "").upper()
        if fmt == "SVG" or lg["url"].lower().split("?")[0].endswith(".svg"):
            continue  # PIL ne lit pas le SVG
        c = lg.get("channel")
        if (lg.get("width") or 0) >= (logos.get(c, {}).get("width") or 0):
            logos[c] = lg
    seen = {}
    for c in json.loads(cached("iorg-channels.json", IORG_CHANNELS, 24 * 3600).decode("utf-8")):
        if c.get("closed") or c.get("is_nsfw") or c.get("id") not in logos:
            continue
        for n in [c.get("name")] + list(c.get("alt_names") or []):
            k = iorg_key(n)
            if k:
                seen.setdefault(k, set()).add(c["id"])
    out = {}
    for k, ids in seen.items():
        if len(ids) == 1:
            lg = logos[list(ids)[0]]
            out[k] = (lg["url"], (lg.get("format") or "").upper())
    return out


def iorg_image(data, fmt):
    """Logo lisible et pas une photo ; logos sombres éclaircis pour les skins sombres (style clair)."""
    from PIL import Image
    img = Image.open(io.BytesIO(data))
    img.load()
    if min(img.size) < 40:
        return None
    img = img.convert("RGBA")
    if fmt == "JPEG" and img.getchannel("A").getextrema()[0] == 255 and abs(float(img.size[0]) / img.size[1] - 1) < 0.15:
        return None  # vignette carrée opaque : souvent une photo, pas un logo
    return img


def lighten_dark(img):
    """Logo presque tout noir/gris foncé : invisible sur fond sombre -> on le passe en blanc."""
    px = img.load()
    w, h = img.size
    op = dark = 0
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a > 128:
                op += 1
                if r + g + b < 210:
                    dark += 1
    if not op or dark < 0.6 * op:
        return img
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a and r + g + b < 210 and max(r, g, b) - min(r, g, b) < 60:
                px[x, y] = (240, 240, 245, a)
    return img


TEXT_BACKUP = "/home/root/backup-picons/text-cards"


def drop_text(texts, added):
    """1.0.4 : plus de picons texte. Les anciens sont déplacés (pas effacés) dans TEXT_BACKUP."""
    n = 0
    for p in sorted(texts):
        if not os.path.isfile(p) or "/picon" not in p:
            continue
        try:
            if not os.path.isdir(TEXT_BACKUP):
                os.makedirs(TEXT_BACKUP)
            import shutil
            shutil.move(p, os.path.join(TEXT_BACKUP, os.path.basename(p)))
            n += 1
        except (IOError, OSError) as e:
            log("carte texte %s non déplacée : %s" % (p, e))
            continue
        if p in added:
            added.remove(p)
    texts.clear()
    return n


def latest_release(style, kind="srp"):
    """Version du jour et adresse de l'archive 220x132 du style choisi.
    kind « srp » (logos par référence, 25 Mo) ou « utf8snp » (logos par nom, 43 Mo, 1.0.3)."""
    info = json.loads(cached("release.json", API, 3 * 3600).decode("utf-8"))
    want = "%s-full.220x132-190x102.%s_" % (kind, STYLES.get(style, style))
    for a in info.get("assets", []):
        n = a.get("name", "")
        if n.startswith(want) and n.endswith(".symlink.tar.xz"):
            return info.get("tag_name", ""), a["browser_download_url"], a.get("size", 0)
    raise IOError("archive %s introuvable dans la version %s" % (want, info.get("tag_name")))


# ---------------------------------------------------------------- correspondances
def match(missing, srp_idx, snp_idx):
    """{chaîne: logo} pour les chaînes trouvées dans l'index picons/picons."""
    found = []
    lidx = None
    for ch in missing:
        logo = None
        if not ch["iptv"]:  # les numéros des chaînes IPTV sont inventés : on cherche par nom
            k = index_key(ch["ref"])
            if k and k not in srp_idx:
                k = k[:-4] + "0000" if len(k) > 4 else k
            if k and k in srp_idx:
                logo = srp_idx[k]
        if not logo:
            for k in name_keys(ch["name"]):
                if k in snp_idx:
                    logo = snp_idx[k]
                    break
        if not logo:  # 1.0.3 : nom simplifié (sans « AR: », HD, TV, Channel…), égalité stricte seulement
            k = loose_key(ch["name"])
            if k:
                if lidx is None:
                    lidx = loose_index(snp_idx)
                logo = lidx.get(k)
        if logo:
            found.append((ch, logo))
    return found


# ---------------------------------------------------------------- images
def fit(img, size):
    """Logo centré dans un cadre transparent de la taille du dossier."""
    from PIL import Image
    img = img.convert("RGBA")
    bbox = img.getbbox()
    if bbox:
        img = img.crop(bbox)
    w, h = size
    mw, mh = int(w * 0.92), int(h * 0.86)
    r = min(float(mw) / img.size[0], float(mh) / img.size[1])
    nw, nh = max(1, int(img.size[0] * r)), max(1, int(img.size[1] * r))
    try:
        rs = Image.Resampling.LANCZOS
    except AttributeError:
        rs = Image.LANCZOS
    img = img.resize((nw, nh), rs)
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    out.paste(img, ((w - nw) // 2, (h - nh) // 2), img)
    return out


FONTS = ("/usr/share/fonts/Roboto-Bold.ttf", "/usr/share/fonts/LiberationSans-Bold.ttf",
         "/usr/share/fonts/DejaVuSans-Bold.ttf", "/usr/share/fonts/DejaVuSans.ttf")


def text_picon(name, size):
    """Picon texte (nom de la chaîne) quand aucun logo n'existe."""
    from PIL import Image, ImageDraw, ImageFont
    w, h = size
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(out)
    m = int(h * 0.06)
    try:
        d.rounded_rectangle((m, m, w - m, h - m), radius=int(h * 0.12), fill=(16, 29, 54, 235), outline=(56, 189, 248, 255), width=max(2, h // 60))
    except AttributeError:
        d.rectangle((m, m, w - m, h - m), fill=(16, 29, 54, 235))
    text = re.sub(r"\s+", " ", name or "?").strip()[:40]
    font_path = next((p for p in FONTS if os.path.exists(p)), None)
    words = text.split(" ")
    best = None
    for fs in range(int(h * 0.30), int(h * 0.09), -2):
        font = ImageFont.truetype(font_path, fs) if font_path else ImageFont.load_default()
        lines, cur = [], ""
        for wd in words:
            t = (cur + " " + wd).strip()
            if d.textlength(t, font=font) <= w - 6 * m or not cur:
                cur = t
            else:
                lines.append(cur)
                cur = wd
        lines.append(cur)
        if len(lines) <= 3 and all(d.textlength(l, font=font) <= w - 6 * m for l in lines) and len(lines) * fs * 1.15 <= h - 6 * m:
            best = (font, lines, fs)
            break
    if not best:
        font = ImageFont.truetype(font_path, int(h * 0.09)) if font_path else ImageFont.load_default()
        best = (font, [text[:18]], int(h * 0.09))
    font, lines, fs = best
    lh = int(fs * 1.15)
    y = (h - lh * len(lines)) // 2
    for l in lines:
        tw = d.textlength(l, font=font)
        d.text(((w - tw) / 2, y), l, font=font, fill=(241, 245, 249, 255))
        y += lh
    return out


# ---------------------------------------------------------------- état / annulation
def load_state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (IOError, OSError, ValueError):
        return {}


def save_state(st):
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.rename(tmp, STATE)


def undo_last():
    """Supprime les picons ajoutés par la dernière mise à jour (et seulement eux)."""
    st = load_state()
    files = st.get("last_added", [])
    n = 0
    for p in files:
        if os.path.isfile(p) and "/picon" in p:
            try:
                os.remove(p)
                n += 1
            except OSError:
                pass
    st["last_added"] = []
    st["text"] = [t for t in st.get("text", []) if os.path.exists(t)]
    st.setdefault("history", []).append({"time": int(time.time()), "undo": n})
    st["history"] = st["history"][-20:]
    save_state(st)
    return n


# ---------------------------------------------------------------- mise à jour
class Stop(Exception):
    pass


FALLBACK = ("/usr/share/enigma2/picon", "/picon")


class Writer(object):
    """Écrit les picons ; si le dossier est plein (clé FAT32 : ~65 000 entrées
    par dossier, ou disque plein), continue dans un autre dossier de picons."""

    def __init__(self, dest):
        self.dest = dest
        self.dirs = [dest] + [d for d in FALLBACK if os.path.realpath(d) != os.path.realpath(dest)]

    def find(self, name):
        for d in self.dirs:
            p = os.path.join(d, name)
            if os.path.isfile(p):
                return p
        return None

    def save(self, img, name, where=None):
        while True:
            p = where or os.path.join(self.dest, name)
            try:
                if not os.path.isdir(os.path.dirname(p)):
                    os.makedirs(os.path.dirname(p))
                img.save(p + ".tmp", "PNG")
                os.rename(p + ".tmp", p)
                return p
            except (IOError, OSError) as e:
                try:
                    os.remove(p + ".tmp")
                except OSError:
                    pass
                if getattr(e, "errno", 0) not in (28, 27, 31, 30) or where:
                    if where:  # remplacement impossible sur place : écrire ailleurs
                        where = None
                        continue
                    raise
                nxt = self.dirs.index(self.dest) + 1
                if nxt >= len(self.dirs):
                    raise
                log("%s plein (%s), suite dans %s" % (self.dest, e, self.dirs[nxt]))
                self.dest = self.dirs[nxt]


def update(folder=None, style="clair", text_fallback=False, e2=E2, progress=None, stop=None):
    """Complète les picons manquants. Retourne un résumé (dict).

    progress(texte, fraction) est appelé régulièrement ; stop() -> True arrête proprement.
    Les picons existants ne sont jamais remplacés.
    """
    def say(txt, frac):
        log(txt)
        if progress:
            progress(txt, frac)
        if stop and stop():
            raise Stop()

    t0 = time.time()
    dirs = picon_dirs(folder)
    if not dirs:
        folder = folder or "/usr/share/enigma2/picon"
        os.makedirs(folder)
        dirs = [folder]
    dest = folder if folder and os.path.isdir(folder) else dirs[0]
    size = target_size(dest)
    say(u"Analyse des chaînes…", 0.02)
    a = analyse(e2, dest, replace_text=True)
    missing = a["missing"]
    texts = text_files()
    res = {"before": len(missing), "upgraded": 0, "logos": 0, "text": 0, "dest": dest, "size": "%dx%d" % size,
           "version": "", "left": [], "seconds": 0, "tvlogos": 0, "iorg": 0, "text_removed": 0}
    if not missing:
        res["seconds"] = int(time.time() - t0)
        return res

    say(u"Lecture de l'index picons/picons…", 0.05)
    srp_idx = load_index("srp.index")
    snp_idx = load_index("snp.index")
    pairs = match(missing, srp_idx, snp_idx)
    need = {}
    for ch, logo in pairs:
        need.setdefault(logo, []).append(ch)
    log("%d manquants, %d trouvés dans l'index, %d logos" % (len(missing), len(pairs), len(need)))

    added = []
    done = set()
    out = Writer(dest)

    def finish():
        st = load_state()
        st["text"] = sorted(t for t in texts if os.path.exists(t))
        if added:  # une mise à jour qui n'ajoute rien garde l'annulation précédente
            st["last_added"] = added
        st["last_run"] = int(time.time())
        st["last_version"] = res["version"]
        st.setdefault("history", []).append({"time": int(time.time()), "logos": res["logos"], "text": res["text"], "version": res["version"]})
        st["history"] = st["history"][-20:]
        save_state(st)

    def pull(kind, want, f0, f1):
        """Lit une archive picons/picons en flux et pose les logos de « want »."""
        tag, url, total = latest_release(style, kind)
        res["version"] = tag
        say(u"Téléchargement des logos du %s…" % tag[:10], f0)
        resp = http_open(url, 60)
        counter = {"n": 0}

        class Counting(object):
            def __init__(self, f):
                self.f = f

            def read(self, n=-1):
                b = self.f.read(n)
                counter["n"] += len(b)
                return b

        from PIL import Image
        last = 0
        try:
            with tarfile.open(fileobj=Counting(resp), mode="r|xz") as tar:
                for m in tar:
                    if counter["n"] - last > 512 * 1024:
                        last = counter["n"]
                        frac = f0 + (f1 - f0) * (float(counter["n"]) / total if total else 0)
                        say(u"Téléchargement : %d / %d Mo — %d logos ajoutés" % (counter["n"] >> 20, total >> 20, res["logos"]), min(frac, f1))
                    if not m.isfile() or "/logos/" not in m.name:
                        continue
                    logo = m.name.rsplit("/", 1)[-1][:-4]
                    if logo not in want:
                        continue
                    data = tar.extractfile(m).read()
                    try:
                        img = fit(Image.open(io.BytesIO(data)), size)
                    except Exception as e:
                        log("logo %s illisible : %s" % (logo, e))
                        continue
                    for ch in want[logo]:
                        name = file_name(ch["ref"]) + ".png"
                        old = out.find(name)
                        if old and old not in texts:
                            continue  # jamais remplacer un picon qui n'est pas à nous
                        if old:
                            texts.discard(old)
                            res["upgraded"] += 1
                        p = out.save(img, name, old)
                        added.append(p)
                        res["logos"] += 1
                        done.add(ch["ref"])
        finally:
            try:
                resp.close()
            except Exception:
                pass

    try:
        if need:
            pull("srp", need, 0.08, 0.5)
            rest = dict((lg, [c for c in chs if c["ref"] not in done]) for lg, chs in need.items())
            rest = dict((lg, chs) for lg, chs in rest.items() if chs)
            if rest:  # 1.0.3 : logos trouvés par nom, absents de l'archive srp
                log("%d logos encore à chercher dans l'archive par nom" % len(rest))
                pull("utf8snp", rest, 0.5, 0.88)

        left = [c for c in missing if c["ref"] not in done]
        if left:  # 1.0.4 : 3e source tv-logos, logo par logo
            try:
                say(u"Recherche dans tv-logos…", 0.89)
                tidx = tvlogos_index()
                want = {}
                for ch in left:
                    p = tidx.get(strict_key(ch["name"]))
                    if p:
                        want.setdefault(p, []).append(ch)
                from PIL import Image
                try:
                    from urllib.parse import quote
                except ImportError:
                    from urllib import quote
                for i, (p, chs) in enumerate(sorted(want.items())):
                    say(u"tv-logos : %d / %d" % (i, len(want)), 0.89 + 0.05 * i / max(1, len(want)))
                    try:
                        img = fit(Image.open(io.BytesIO(http_get(TVLOGOS_RAW + quote(p.encode("utf-8"))))), size)
                    except Exception as e:
                        log("tv-logos %s illisible : %s" % (p, e))
                        continue
                    for ch in chs:
                        name = file_name(ch["ref"]) + ".png"
                        old = out.find(name)
                        if old and old not in texts:
                            continue
                        if old:
                            texts.discard(old)
                            res["upgraded"] += 1
                        added.append(out.save(img, name, old))
                        res["logos"] += 1
                        res["tvlogos"] += 1
                        done.add(ch["ref"])
            except Stop:
                raise
            except Exception as e:
                log("tv-logos indisponible : %s" % e)
            left = [c for c in missing if c["ref"] not in done]
        if left:  # 1.0.5 : 4e source, base ouverte iptv-org (vrais logos, jamais de texte)
            try:
                say(u"Recherche dans la base iptv-org…", 0.94)
                idx = iorg_index()
                want = {}
                for ch in left:
                    hit = idx.get(iorg_key(ch["name"]))
                    if hit:
                        want.setdefault(hit, []).append(ch)
                for i, ((url, fmt), chs) in enumerate(sorted(want.items())):
                    say(u"iptv-org : %d / %d" % (i, len(want)), 0.94 + 0.05 * i / max(1, len(want)))
                    try:
                        src = iorg_image(http_get(url, 20), fmt)
                        if src is None:
                            continue
                        img = lighten_dark(fit(src, size)) if style == "clair" else fit(src, size)
                    except Exception as e:
                        log("iptv-org logo illisible pour %s : %s" % (chs[0]["name"], e))
                        continue
                    for ch in chs:
                        name = file_name(ch["ref"]) + ".png"
                        old = out.find(name)
                        if old and old not in texts:
                            continue
                        if old:
                            texts.discard(old)
                            res["upgraded"] += 1
                        added.append(out.save(img, name, old))
                        res["logos"] += 1
                        res["iorg"] += 1
                        done.add(ch["ref"])
            except Stop:
                raise
            except Exception as e:
                log("iptv-org indisponible : %s" % e)
            left = [c for c in missing if c["ref"] not in done]
        if not text_fallback:
            res["text_removed"] = drop_text(texts, added)
        if text_fallback and left:
            for i, ch in enumerate(left):
                if i % 25 == 0:
                    say(u"Picons texte : %d / %d" % (i, len(left)), 0.9 + 0.09 * i / len(left))
                if not ch["name"]:
                    continue
                name = file_name(ch["ref"]) + ".png"
                if out.find(name):
                    done.add(ch["ref"])  # déjà un picon texte
                    continue
                p = out.save(text_picon(ch["name"], size), name)
                texts.add(p)
                added.append(p)
                done.add(ch["ref"])
                res["text"] += 1
        res["left"] = [c for c in missing if c["ref"] not in done]
        res["dest"] = out.dest
    finally:
        finish()  # même après une erreur : l'annulation (BLEU) connaît tous les fichiers ajoutés
    res["seconds"] = int(time.time() - t0)
    say(u"Terminé", 1.0)
    return res


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "analyse":
        a = analyse()
        print("dossiers", a["dirs"], "chaines", a["total"], "sat", a["sat"], "iptv", a["iptv"],
              "manquants sat", a["miss_sat"], "iptv", a["miss_iptv"])
    elif len(sys.argv) > 1 and sys.argv[1] == "match":
        a = analyse()
        pairs = match(a["missing"], load_index("srp.index"), load_index("snp.index"))
        print("trouvés", len(pairs), "sur", len(a["missing"]),
              "sat", sum(1 for c, _ in pairs if not c["iptv"]), "iptv", sum(1 for c, _ in pairs if c["iptv"]))
    elif len(sys.argv) > 1 and sys.argv[1] == "undo":
        print("supprimés", undo_last())
    else:
        print("usage: engine.py analyse|match|undo")
