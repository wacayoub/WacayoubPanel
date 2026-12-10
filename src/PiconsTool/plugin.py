# -*- coding: utf-8 -*-
# Picons Tool - complète les picons des chaînes qui n'en ont pas.
# Logos : projet picons/picons (GPL-3.0), mis à jour chaque jour.
import os
import threading
import time

from enigma import eTimer, getDesktop
from Components.ActionMap import ActionMap
from Components.ConfigList import ConfigListScreen
from Components.Label import Label
from Components.ProgressBar import ProgressBar
from Components.ScrollLabel import ScrollLabel
from Components.config import config, ConfigSelection, ConfigSubsection, ConfigYesNo, getConfigListEntry
from Plugins.Plugin import PluginDescriptor
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen

from . import engine as E

VERSION = "1.0.5"
SC = (getDesktop(0).size().width() or 1920) / 1920.0

config.plugins.piconstool = ConfigSubsection()
config.plugins.piconstool.style = ConfigSelection(default="clair", choices=[
    ("clair", u"Clair sur fond transparent"), ("sombre", u"Sombre sur fond transparent"), ("reflet", u"Sombre avec reflet")])
config.plugins.piconstool.text = ConfigYesNo(default=False)  # 1.0.4 : plus de picons texte (option retirée de l'écran)
config.plugins.piconstool.auto = ConfigSelection(default="non", choices=[
    ("non", u"Non"), ("7", u"Chaque semaine"), ("1", u"Chaque jour")])
config.plugins.piconstool.folder = ConfigSelection(default="auto", choices=[("auto", u"Automatique")] + [
    (d, d) for d in E.PICON_DIRS])


def s(v):
    return int(round(v * SC))


def folder():
    f = config.plugins.piconstool.folder.value
    if f != "auto" and os.path.isdir(f):
        return f
    try:
        p = config.picon.set0.path.value.rstrip("/")
        if p and os.path.isdir(p):
            return p
    except AttributeError:
        pass
    return E.best_dir() or "/usr/share/enigma2/picon"


class Job(object):
    """Une seule mise à jour à la fois, dans un thread, pour ne pas bloquer l'image."""
    thread = None
    text = u""
    frac = 0.0
    result = None
    error = None
    stop = False

    @classmethod
    def running(cls):
        return cls.thread is not None and cls.thread.is_alive()

    @classmethod
    def start(cls):
        if cls.running():
            return False
        cls.text, cls.frac, cls.result, cls.error, cls.stop = u"Démarrage…", 0.0, None, None, False

        def run():
            try:
                os.nice(10)
            except (AttributeError, OSError):
                pass
            try:
                cls.result = E.update(folder(), config.plugins.piconstool.style.value,
                                      False,
                                      progress=cls._progress, stop=lambda: cls.stop)
            except E.Stop:
                cls.error = u"Arrêtée. Les picons déjà ajoutés restent (BLEU pour les retirer)."
            except Exception as e:  # réseau, disque…
                E.log("erreur : %r" % e)
                cls.error = u"Erreur : %s" % e
        cls.thread = threading.Thread(target=run, name="PiconsTool")
        cls.thread.daemon = True
        cls.thread.start()
        return True

    @classmethod
    def _progress(cls, text, frac):
        cls.text, cls.frac = text, frac


def summary(res):
    if not res:
        return u""
    if res["before"] == 0:
        return u"Toutes les chaînes ont déjà un picon."
    t = u"%d logos ajoutés" % res["logos"]
    if res.get("upgraded"):
        t += u" (dont %d remplacent un picon texte)" % res["upgraded"]
    if res.get("tvlogos"):
        t += u", dont %d de tv-logos" % res["tvlogos"]
    if res.get("iorg"):
        t += u", %d de la base iptv-org" % res["iorg"]
    if res.get("text_removed"):
        t += u", %d picons texte retirés (sauvegardés)" % res["text_removed"]
    if res["left"]:
        t += u", %d chaînes sans nom laissées" % len(res["left"])
    return t + u" — %d min %02d s." % (res["seconds"] // 60, res["seconds"] % 60)


class PiconsTool(ConfigListScreen, Screen):
    skin = """
    <screen name="PiconsTool" position="center,center" size="%(W)d,%(H)d" title="Picons Tool" backgroundColor="#0B1628" flags="wfNoBorder">
        <eLabel position="0,0" size="%(W)d,%(hh)d" backgroundColor="#101D36" zPosition="-1" />
        <eLabel text="Picons Tool" position="%(m)d,%(t)d" size="%(w2)d,%(th)d" font="Regular;%(f1)d" foregroundColor="#7DD3FC" backgroundColor="#101D36" transparent="1" />
        <widget name="ver" position="%(vx)d,%(t)d" size="%(vw)d,%(th)d" font="Regular;%(f3)d" halign="right" valign="center" foregroundColor="#8C9AB0" backgroundColor="#101D36" transparent="1" />
        <widget name="stats" position="%(m)d,%(sy)d" size="%(iw)d,%(sh)d" font="Regular;%(f2)d" foregroundColor="#F1F5F9" backgroundColor="#0B1628" transparent="1" />
        <widget name="config" position="%(m)d,%(cy)d" size="%(iw)d,%(ch)d" font="Regular;%(f2)d" itemHeight="%(ih)d" scrollbarMode="showOnDemand" backgroundColor="#0B1628" foregroundColor="#F1F5F9" backgroundColorSelected="#1E3A8A" foregroundColorSelected="#FFFFFF" transparent="1" />
        <widget name="status" position="%(m)d,%(py)d" size="%(iw)d,%(ph)d" font="Regular;%(f3)d" foregroundColor="#FBBF24" backgroundColor="#0B1628" transparent="1" />
        <widget name="bar" position="%(m)d,%(by)d" size="%(iw)d,%(bh)d" backgroundColor="#1E293B" foregroundColor="#38BDF8" borderWidth="0" />
        <eLabel position="%(m)d,%(ky)d" size="%(kd)d,%(kh)d" backgroundColor="#DC2626" />
        <eLabel position="%(k2)d,%(ky)d" size="%(kd)d,%(kh)d" backgroundColor="#16A34A" />
        <eLabel position="%(k3)d,%(ky)d" size="%(kd)d,%(kh)d" backgroundColor="#EAB308" />
        <eLabel position="%(k4)d,%(ky)d" size="%(kd)d,%(kh)d" backgroundColor="#2563EB" />
        <widget name="key_red" position="%(t1)d,%(ly)d" size="%(kw)d,%(lh)d" font="Regular;%(f3)d" foregroundColor="#F1F5F9" backgroundColor="#0B1628" transparent="1" />
        <widget name="key_green" position="%(t2)d,%(ly)d" size="%(kw)d,%(lh)d" font="Regular;%(f3)d" foregroundColor="#F1F5F9" backgroundColor="#0B1628" transparent="1" />
        <widget name="key_yellow" position="%(t3)d,%(ly)d" size="%(kw)d,%(lh)d" font="Regular;%(f3)d" foregroundColor="#F1F5F9" backgroundColor="#0B1628" transparent="1" />
        <widget name="key_blue" position="%(t4)d,%(ly)d" size="%(kw)d,%(lh)d" font="Regular;%(f3)d" foregroundColor="#F1F5F9" backgroundColor="#0B1628" transparent="1" />
    </screen>""" % dict(
        W=s(1280), H=s(800), hh=s(84), m=s(40), t=s(18), w2=s(700), th=s(50), f1=s(40), f2=s(30), f3=s(26),
        vx=s(760), vw=s(480), sy=s(110), iw=s(1200), sh=s(240), cy=s(370), ch=s(200), ih=s(50),
        py=s(590), ph=s(70), by=s(668), bh=s(14),
        ky=s(730), kd=s(10), kh=s(40), ly=s(728), lh=s(44), kw=s(260),
        k2=s(340), k3=s(640), k4=s(940), t1=s(60), t2=s(360), t3=s(660), t4=s(960))

    def __init__(self, session):
        Screen.__init__(self, session)
        ConfigListScreen.__init__(self, [], session=session)
        self.setTitle("Picons Tool")
        self["ver"] = Label(u"v%s · logos picons/picons, tv-logos, iptv-org" % VERSION)
        self["stats"] = Label(u"Analyse des chaînes…")
        self["status"] = Label(u"")
        self["bar"] = ProgressBar()
        self["key_red"] = Label(u"Fermer")
        self["key_green"] = Label(u"Mettre à jour")
        self["key_yellow"] = Label(u"Chaînes sans picon")
        self["key_blue"] = Label(u"Annuler la dernière")
        self["actions"] = ActionMap(["SetupActions", "ColorActions"], {
            "red": self.close_screen, "cancel": self.close_screen,
            "green": self.go,
            "yellow": self.show_missing, "blue": self.undo,
        }, -2)
        self.info = None
        self.list_build()
        self.timer = eTimer()
        try:
            self.timer.callback.append(self.tick)
        except AttributeError:
            self.timer_conn = self.timer.timeout.connect(self.tick)
        self.onLayoutFinish.append(self.first)

    def list_build(self):
        c = config.plugins.piconstool
        self["config"].list = [
            getConfigListEntry(u"Style des logos", c.style),
            getConfigListEntry(u"Mise à jour automatique", c.auto),
            getConfigListEntry(u"Dossier des picons", c.folder),
        ]

    def first(self):
        self["bar"].setValue(0)
        if Job.running():
            self.timer.start(500, False)
        else:
            self.refresh()

    def refresh(self):
        try:
            self.info = E.analyse(folder=folder())
        except Exception as e:
            self["stats"].setText(u"Analyse impossible : %s" % e)
            return
        a = self.info
        st = E.load_state()
        last = st.get("last_run")
        when = time.strftime("%d/%m/%Y %H:%M", time.localtime(last)) if last else u"jamais"
        have = a["total"] - len(a["missing"])
        txt = (u"Chaînes dans les bouquets : %d  (satellite %d · IPTV %d)\n"
               u"Avec picon : %d     Sans picon : %d  (satellite %d · IPTV %d)\n"
               u"Picons texte encore présents : %d (retirés à la prochaine mise à jour)\n"
               u"Dossier : %s   ·   dernière mise à jour : %s") % (
            a["total"], a["sat"], a["iptv"], have, len(a["missing"]), a["miss_sat"], a["miss_iptv"],
            len(E.text_files()), folder(), when)
        self["stats"].setText(txt)
        pct = int(100.0 * have / a["total"]) if a["total"] else 100
        self["bar"].setValue(pct)
        if not self["status"].getText():
            self["status"].setText(u"%d %% des chaînes ont un picon. VERT pour compléter les autres." % pct)

    def go(self):
        if Job.running():
            self.session.openWithCallback(self.stop_answer, MessageBox,
                                          u"Une mise à jour est en cours.\nL'arrêter ?", MessageBox.TYPE_YESNO, default=False)
            return
        for x in self["config"].list:
            x[1].save()
        config.plugins.piconstool.save()
        Job.start()
        self["status"].setText(Job.text)
        self.timer.start(500, False)

    def stop_answer(self, yes):
        if yes:
            Job.stop = True

    def tick(self):
        self["status"].setText(Job.text)
        self["bar"].setValue(int(Job.frac * 100))
        if not Job.running():
            self.timer.stop()
            msg = Job.error or summary(Job.result)
            self["status"].setText(msg)
            self.refresh()
            self["status"].setText(msg)

    def show_missing(self):
        if self.info is None:
            return
        rows = []
        for c in sorted(self.info["missing"], key=lambda c: (c["bouquet"].lower(), c["name"].lower())):
            rows.append(u"%s  ·  %s%s" % (c["name"] or u"(sans nom)", c["bouquet"], u"  ·  IPTV" if c["iptv"] else u""))
        self.session.open(MissingList, rows)

    def undo(self):
        n = len(E.load_state().get("last_added", []))
        if Job.running() or not n:
            self["status"].setText(u"Rien à annuler." if not n else u"Attendez la fin de la mise à jour.")
            return
        self.session.openWithCallback(self.undo_answer, MessageBox,
                                      u"Retirer les %d picons ajoutés par la dernière mise à jour ?\n"
                                      u"Les autres picons ne sont pas touchés." % n, MessageBox.TYPE_YESNO, default=False)

    def undo_answer(self, yes):
        if yes:
            n = E.undo_last()
            self["status"].setText(u"%d picons retirés." % n)
            self.refresh()

    def close_screen(self):
        for x in self["config"].list:
            x[1].save()
        config.plugins.piconstool.save()
        self.timer.stop()
        self.close()


class MissingList(Screen):
    skin = """
    <screen name="PiconsToolMissing" position="center,center" size="%(W)d,%(H)d" title="Chaînes sans picon" backgroundColor="#0B1628">
        <widget name="text" position="%(m)d,%(m)d" size="%(w)d,%(h)d" font="Regular;%(f)d" foregroundColor="#F1F5F9" backgroundColor="#0B1628" transparent="1" />
    </screen>""" % dict(W=s(1280), H=s(800), m=s(30), w=s(1220), h=s(740), f=s(26))

    def __init__(self, session, rows):
        Screen.__init__(self, session)
        self.setTitle(u"Chaînes sans picon (%d)" % len(rows))
        self["text"] = ScrollLabel(u"\n".join(rows) if rows else u"Aucune : toutes les chaînes ont un picon.")
        self["actions"] = ActionMap(["OkCancelActions", "DirectionActions"], {
            "cancel": self.close, "ok": self.close,
            "up": self["text"].pageUp, "down": self["text"].pageDown,
            "left": self["text"].pageUp, "right": self["text"].pageDown,
        }, -1)


# ---------------------------------------------------------------- mise à jour automatique
_auto = None


def auto_check():
    days = config.plugins.piconstool.auto.value
    if days == "non" or Job.running():
        return
    last = E.load_state().get("last_run", 0)
    if time.time() - last >= int(days) * 86400 - 3600:
        E.log("mise à jour automatique")
        Job.start()


def sessionstart(reason, **kwargs):
    global _auto
    if reason == 0 and _auto is None:
        _auto = eTimer()
        try:
            _auto.callback.append(auto_check)
        except AttributeError:
            _auto.conn = _auto.timeout.connect(auto_check)
        _auto.start(3 * 3600 * 1000, False)  # vérifie toutes les 3 h (première fois 3 h après le démarrage)


def main(session, **kwargs):
    session.open(PiconsTool)


def Plugins(**kwargs):
    return [
        PluginDescriptor(name="Picons Tool", description=u"Ajouter les picons des chaînes qui n'en ont pas",
                         where=PluginDescriptor.WHERE_PLUGINMENU, icon="plugin.png", fnc=main),
        PluginDescriptor(name="Picons Tool", description=u"Ajouter les picons manquants",
                         where=PluginDescriptor.WHERE_EXTENSIONSMENU, fnc=main),
        PluginDescriptor(where=PluginDescriptor.WHERE_SESSIONSTART, fnc=sessionstart),
    ]
