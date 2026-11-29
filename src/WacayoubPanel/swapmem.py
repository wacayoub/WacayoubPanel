# -*- coding: utf-8 -*-
"""Virtual memory (swap file on a USB stick or hard disk). No enigma2 imports.

The panel creates one file, wacayoub.swap, and remembers it in CONF; 'python3 -I swapmem.py ensure'
(run when the receiver starts) switches it on again once the disk is mounted.
"""
import os
import subprocess
import sys
import time

NAME = "wacayoub.swap"
CONF = "/etc/enigma2/wacayoub-swap.conf"
SIZES = (256, 512, 1024)
GOOD_FS = ("ext2", "ext3", "ext4", "vfat")  # swap files do not work on NTFS / exFAT / network shares
KEEP_FREE_MB = 100


def _read(path):
    try:
        with open(path) as fh:
            return fh.read()
    except (IOError, OSError):
        return ""


def swaps(text=None):
    """[(name, size MB, used MB)] of the active swap areas."""
    out = []
    for line in (_read("/proc/swaps") if text is None else text).splitlines()[1:]:
        p = line.split()
        if len(p) >= 4 and p[2].isdigit() and p[3].isdigit():
            out.append((p[0].replace("\\040", " "), int(p[2]) // 1024, int(p[3]) // 1024))
    return out


def kind(name):
    if name.startswith("/dev/zram"):
        return u"mémoire compressée de l'image"
    if os.path.basename(name) == NAME:
        return u"fichier créé par le panel"
    return u"autre swap"


def disks(mounts=None, root_dev=None):
    """[(mount point, filesystem, free MB)] where a swap file may be put: real disks, not the system flash."""
    if root_dev is None:
        root_dev = os.stat("/").st_dev
    out, seen = [], set()
    for line in (_read("/proc/mounts") if mounts is None else mounts).splitlines():
        p = line.split()
        if len(p) < 4 or not p[1].startswith("/media/") or not p[0].startswith("/dev/") or p[0] in seen:
            continue
        mnt = p[1].replace("\\040", " ")
        try:
            if os.stat(mnt).st_dev == root_dev:
                continue
            st = os.statvfs(mnt)
        except (OSError, AttributeError):
            continue
        seen.add(p[0])
        if "ro" in p[3].split(","):
            continue
        out.append((mnt, p[2], st.f_bavail * st.f_frsize // (1024 * 1024)))
    return out


def fits(free_mb, size_mb):
    return free_mb >= size_mb + KEEP_FREE_MB


def own_files(mounts=None):
    """Swap files made by the panel that exist now (the remembered one and any wacayoub.swap on a disk)."""
    found = []
    candidates = [_read(CONF).strip()] + [os.path.join(m, NAME) for m, _f, _s in disks(mounts)]
    for f in candidates:
        if f and os.path.basename(f) == NAME and os.path.isfile(f) and f not in found:
            found.append(f)
    return found


def q(path):
    return "'" + path.replace("'", "'\\''") + "'"


def create_script(mount, size_mb):
    f = os.path.join(mount, NAME).replace("\\", "/")
    return (u"echo '=== Mémoire virtuelle : %(size)d Mo ==='\n"
            u"F=%(f)s\n"
            u"grep -q %(m)s /proc/mounts || { echo 'Disque non monté.'; exit 1; }\n"
            + remove_lines() +
            u"echo 'Création du fichier (cela peut prendre quelques minutes sur une clé USB)…'\n"
            u"dd if=/dev/zero of=\"$F\" bs=1M count=%(size)d 2>/dev/null && { chmod 600 \"$F\" 2>/dev/null; true; } "
            u"&& mkswap \"$F\" >/dev/null && swapon \"$F\"\n"
            u"if grep -q 'wacayoub.swap' /proc/swaps; then\n"
            u"  echo \"$F\" > %(conf)s\n"
            u"  echo 'OK : mémoire virtuelle active, remise à chaque démarrage.'\n"
            u"else\n"
            u"  rm -f \"$F\"; echo 'ÉCHEC : ce disque ne permet pas la mémoire virtuelle.'; exit 1\n"
            u"fi\n"
            u"free\n") % {"size": size_mb, "f": q(f), "m": q(" %s " % mount), "conf": CONF}


def remove_lines():
    """Switch off and delete the panel's files; a file still in use is never deleted (no % signs: see create)."""
    return (u"for S in $(cat " + CONF + u" 2>/dev/null) /media/*/wacayoub.swap; do\n"
            u"  [ -f \"$S\" ] || continue\n"
            u"  swapoff \"$S\" 2>/dev/null\n"
            u"  if grep -q \"^$S \" /proc/swaps; then echo \"Mémoire trop remplie : $S reste actif, redémarrez puis recommencez.\"; exit 1; fi\n"
            u"  rm -f \"$S\"; sed -i \"\\#^$S #d\" /etc/fstab; echo \"Ancien fichier supprimé : $S\"\n"
            u"done\n"
            u"rm -f " + CONF + u"\n")


def remove_script():
    return u"echo '=== Supprimer la mémoire virtuelle ==='\n" + remove_lines() + u"echo 'Terminé.'\nfree\n"


def ensure(wait=90):
    """At startup: switch the remembered file on again (the disk may be mounted a little later)."""
    f = _read(CONF).strip()
    if not f or os.path.basename(f) != NAME:
        return 0
    for _ in range(max(1, wait // 5)):
        if any(n == f for n, _s, _u in swaps()):
            return 0
        if os.path.isfile(f):
            return subprocess.call(["swapon", f])
        time.sleep(5)
    return 1


if __name__ == "__main__":
    if sys.argv[1:] == ["ensure"]:
        raise SystemExit(ensure())
    for row in swaps():
        print("%s  %d MB  used %d" % row)
    print(disks())
