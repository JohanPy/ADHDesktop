# ADHDesktop (Guide en français)

**Blocs de focus, protection des pauses et planification de journée pensés pour les profils TDAH sous Linux.**

[English](README.md) · [Français](README.fr.md)

ADHDesktop vous aide à **démarrer une tâche sans friction**, **ne voir que la micro-étape en cours**, **protéger vos pauses et soirées**, et **découvrir les options progressivement** — sans surcharge visuelle, sans score ni culpabilisation.

Il fonctionne entièrement **en local** dès l'installation, et s'intègre optionnellement à **Nextcloud Calendar** (Login Flow v2 / CalDAV) et **Nextcloud Notes**.

---

## Compatibilité bureaux Linux

| Environnement | Session | Icône de barre | Filtre chaud | Détection AFK | Verrouillage | Compagnon natif |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Cinnamon** | X11 | `XApp.StatusIcon` (natif) | Rampe gamma `xrandr` | `libXss` / `xprintidle` | `loginctl` / `cinnamon-screensaver-command` | Icône XApp intégrée |
| **GNOME** | Wayland & X11 | `AyatanaAppIndicator3` / `AppIndicator3` / SNI | Éclairage nocturne (`gsettings`, sauvegarde/restauration) | `org.gnome.Mutter.IdleMonitor` D-Bus | `loginctl` / `org.gnome.ScreenSaver` | [Extension GNOME Shell 45–48](desktop/gnome/adhdesktop@adhdesktop.org/README.md) |
| **KDE Plasma** | Wayland & X11 | `StatusNotifierItem` D-Bus + `dbusmenu` natif | Aperçu KWin `NightLight` / `NightColor` | `org.freedesktop.ScreenSaver` D-Bus | `loginctl` / `qdbus6` / `gdbus` | [Plasmoid KDE Plasma 6](desktop/kde/org.adhdesktop.plasmoid/README.md) |

---

## Langues prises en charge

- **English** (`en`)
- **Français** (`fr`)
- **Italiano** (`it`)
- **Español** (`es`)
- **Deutsch** (`de`)

Choisissez **Défaut système** (`auto`) ou une langue précise dans **Préférences → Langue**.

---

## Installation rapide

### Dépendances système

- **Debian / Ubuntu / Linux Mint** :
  ```bash
  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-notify-0.7 python3-dbus gettext
  ```
- **Fedora** :
  ```bash
  sudo dnf install python3-gobject gtk3 libnotify python3-dbus gettext
  ```
- **Arch Linux** :
  ```bash
  sudo pacman -S python-gobject gtk3 libnotify python-dbus gettext
  ```

### Installer ADHDesktop

```bash
git clone https://github.com/adhdesktop/adhdesktop.git
cd adhdesktop
./scripts/install.sh --autostart
```

Options utiles :
- `--with-gnome-extension` : installe l'extension GNOME Shell 45–48
- `--with-kde-plasmoid` : installe le Plasmoid KDE Plasma 6
- `--systemd` : installe et active le service `systemd --user`

Désinstallation propre (conserve vos données et réglages) : `./scripts/uninstall.sh`.

---

## Les 9 fonctionnalités progressives (`[features]`)

Toutes démarrent désactivées par défaut (seule `guided_discovery = true` est active) afin de garder l'interface légère. Activez-les une par une via le bandeau guidé, l'onglet **Préférences → ✨ Découverte** (packs **Essentiel**, **Pack Focus**, **Tout activer**), ou `adhdesktop feature enable <nom>`.

1. `ignition_5min` — Amorçage **« Juste 5 min »** (continue en silence après la grâce).
2. `subtasks_tunnel` — Sous-tâches **mode tunnel** (`1/4` dans le tray, `✅ Étape faite`).
3. `quick_capture` — **Capture éclair** 1 ligne (`Idée`, `Pour demain`, `Imprévu urgent`).
4. `reservoir` — **Réservoir** (`tasks.json`) + **Vue Suggestions** filtrée.
5. `notes_bridge` — Pont **Nextcloud Notes** sans conflit (`inbox-tasks.md` / `tasks-overview.md`).
6. `templates_recurrences` — **4 modèles 1-clic** + **3 récurrences singleton**.
7. `routines_bar` — **Routines 1-clic** (`🍽️ Repas`, `☕ Pause`, `🧹 Ménage rapide`).
8. `evening_recap` — **Micro-bilan du soir (30 s)** factuel + report 1-clic.
9. `time_calibration` — **Calibration neutre** (médiane + P25–P75 depuis `time_log.jsonl`).

## Licence

Distribué sous licence **GNU GPL v3.0 or later (`GPL-3.0-or-later`)** — voir [LICENSE](LICENSE).
